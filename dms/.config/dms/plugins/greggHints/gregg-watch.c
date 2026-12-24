// gregg-watch: suggest Gregg briefs while you type, anywhere on the desktop.
//
// Reads key events from keyd's virtual keyboard (read-only, never grabbed),
// walks a lexicon tree (trie) of the brief words one node per keystroke, and
// prints "word<TAB>code" when a word that has a brief was typed in full.
// The DMS plugin next to this file shows that line as a small overlay.
//
// Privacy: only the current few words are held in memory, nothing is logged,
// and the only output is the brief word that was just completed.
//
// Build:  cc -O2 -Wall -o gregg-watch gregg-watch.c
// Usage:  gregg-watch [brief-file...]     (default: espanso match/shorthand.yml)
//         gregg-watch -t [brief-file...]  test mode: read typing scripts on stdin

#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define KBD_NAME "keyd virtual keyboard"
#define MAXCUR 8
#define MAXPTR 16

// ---------------------------------------------------------------- lexicon tree

// Compact trie: each node points to its first child and its next sibling, so
// a node costs 16 bytes whatever the alphabet (~116k nodes for 50k words).
// A step down the tree scans at most 28 siblings.
typedef struct {
    unsigned int child;          // first child, 0 = none (nodes 0/1 are roots)
    unsigned int sibling;        // next child of the same parent, 0 = none
    int brief;                   // index into words/codes, or -1
    unsigned char k;             // this node's character slot
} Node;

enum { ROOT_W = 0, ROOT_C = 1 };     // word tree, code tree
static Node *nodes;
static int nnodes, cap_nodes;
static char **words, **codes;
static int nbriefs, cap_briefs;
static int held = -1;           // word that may start a phrase ("thank" -> "thank you")

static int slot(int c) {
    if (c >= 'a' && c <= 'z') return c - 'a';
    if (c == '\'') return 26;
    if (c == ' ') return 27;
    return -1;
}

static int new_node(int k) {
    if (nnodes == cap_nodes) {
        int cap = cap_nodes ? cap_nodes * 2 : 4096;
        Node *grown = realloc(nodes, (size_t)cap * sizeof *nodes);
        if (!grown) return -1;
        nodes = grown;
        cap_nodes = cap;
    }
    nodes[nnodes] = (Node){ 0, 0, -1, (unsigned char)k };
    return nnodes++;
}

static int child(int n, int k) {                // 0 = no such child
    for (unsigned int c = nodes[n].child; c; c = nodes[c].sibling)
        if (nodes[c].k == k) return (int)c;
    return 0;
}

static void insert(int root, const char *s, int b) {
    int n = root;
    for (; *s; s++) {
        int k = slot(*s);
        if (k < 0) return;                      // not plain prose; skip
        int m = child(n, k);
        if (!m) {
            m = new_node(k);
            if (m < 0) return;
            nodes[m].sibling = nodes[n].child;
            nodes[n].child = (unsigned int)m;
        }
        n = m;
    }
    // Same word twice (a brief and a typo fix): keep the shorter code.
    int old = nodes[n].brief;
    if (root == ROOT_W && old >= 0 && strlen(codes[old]) <= strlen(codes[b])) return;
    nodes[n].brief = b;
}

static int add_brief(char *word, char *code) {  // grows the word/code lists
    if (nbriefs == cap_briefs) {
        int cap = cap_briefs ? cap_briefs * 2 : 1024;
        char **w = realloc(words, (size_t)cap * sizeof *words);
        if (!w) return -1;
        words = w;
        char **c = realloc(codes, (size_t)cap * sizeof *codes);
        if (!c) return -1;
        codes = c;
        cap_briefs = cap;
    }
    words[nbriefs] = word;
    codes[nbriefs] = code;
    return nbriefs++;
}

static char *clean(char *s) {                   // trim, unquote, lowercase
    s[strcspn(s, "\r\n")] = 0;
    while (*s == ' ') s++;
    size_t l = strlen(s);
    while (l && s[l - 1] == ' ') s[--l] = 0;
    if (l >= 2 && (s[0] == '"' || s[0] == '\'') && s[l - 1] == s[0]) { s[l - 1] = 0; s++; }
    for (char *p = s; *p; p++) *p = (char)tolower((unsigned char)*p);
    return s;
}

#define MAXFILES 8
static const char *files[MAXFILES];
static int nfiles;
static time_t file_mtime[MAXFILES];   // 0 = missing

static time_t mtime_of(const char *path) {
    struct stat st;
    return stat(path, &st) ? 0 : st.st_mtime;
}

static int briefs_changed(void) {
    for (int i = 0; i < nfiles; i++)
        if (mtime_of(files[i]) != file_mtime[i]) return 1;
    return 0;
}

static void read_brief_file(int i) {
    file_mtime[i] = mtime_of(files[i]);
    FILE *f = fopen(files[i], "r");
    if (!f) return;                     // theory.yml is optional
    char line[512], trig[256] = "";
    while (fgets(line, sizeof line, f)) {
        if (!strncmp(line, "- trigger:", 10)) {
            snprintf(trig, sizeof trig, "%s", clean(line + 10));
        } else if (trig[0] && !strncmp(line, "  replace:", 10)) {
            int b = add_brief(strdup(clean(line + 10)), strdup(trig));
            if (b < 0) break;
            // Typo fixes (teh -> the) share the file; only hint real briefs.
            if (strlen(codes[b]) < strlen(words[b])) insert(ROOT_W, words[b], b);
            insert(ROOT_C, codes[b], b);
            trig[0] = 0;
        }
    }
    fclose(f);
}

// (Re)build both trees from every brief file. Later files can't override
// earlier ones in practice: the theory builder skips codes already in use.
static int load_briefs(void) {
    held = -1;                     // indices change on reload
    for (int i = 0; i < nbriefs; i++) { free(words[i]); free(codes[i]); }
    nbriefs = 0;
    nnodes = 0;
    new_node(0);
    new_node(0);
    for (int i = 0; i < nfiles; i++) read_brief_file(i);
    return nbriefs;
}

// ---------------------------------------------------------------- typing state

static int cur[MAXCUR], ncur;   // live word-tree cursors, one per word start
static int ccur;                // code-tree cursor for the current word, -1 dead
static int wlen;                // letters in the current word
static char buf[128];           // letters/spaces since the last hard boundary
static int blen;
static int pending = -1;        // brief to show if the next key ends the sentence

static int live, lost;
enum { ESP_ON, ESP_OFF, ESP_DEAD };

static int espanso_state(void) {
    static long off;
    static int enabled = 1;
    const char *home = getenv("HOME") ? getenv("HOME") : "";
    char path[512], line[1024];
    snprintf(path, sizeof path, "%s/.cache/espanso/espanso-worker.lock", home);
    int fd = open(path, O_RDWR | O_CLOEXEC);
    if (fd < 0) return ESP_DEAD;
    int dead = !flock(fd, LOCK_EX | LOCK_NB);
    close(fd);
    if (dead) return ESP_DEAD;
    snprintf(path, sizeof path, "%s/.cache/espanso/espanso.log", home);
    FILE *f = fopen(path, "re");
    if (!f) return ESP_ON;
    struct stat st;
    if (!fstat(fileno(f), &st) && st.st_size < off) off = 0;
    fseek(f, off, SEEK_SET);
    while (fgets(line, sizeof line, f)) {
        if (strstr(line, "is_enabled = false")) enabled = 0;
        else if (strstr(line, "is_enabled = true") || strstr(line, "using EVDEVInjector")) enabled = 1;
    }
    off = ftell(f);
    fclose(f);
    return enabled ? ESP_ON : ESP_OFF;
}

static void emit(int b) {
    int state = live ? espanso_state() : ESP_ON;
    if (state == ESP_OFF) return;
    if (state == ESP_DEAD) printf("espanso\tnot running\n");
    else printf("%s\t%s\n", words[b], codes[b]);
    fflush(stdout);
}

static void flush_held(void) {  // no phrase followed: show the word after all
    if (held >= 0) emit(held);
    held = -1;
}

static void reset_state(void) {
    cur[0] = ROOT_W; ncur = 1; ccur = ROOT_C; wlen = 0; blen = 0; lost = 0;
}

static void reset(void) {       // clean start of a new word
    flush_held();
    reset_state();
}

static void desync(void) {      // lost track of the text: ignore until a space
    flush_held();
    ncur = 0; ccur = -1; wlen = 0; blen = 0; pending = -1; lost = 1;
}

static void letter(int c) {
    int k = slot(c), n = 0;
    for (int i = 0; i < ncur; i++) {
        int m = child(cur[i], k);
        if (m) cur[n++] = m;
    }
    ncur = n;
    int cm = ccur >= 0 ? child(ccur, k) : 0;
    ccur = cm ? cm : -1;
    wlen++;
    if (blen < (int)sizeof buf - 1) buf[blen++] = (char)c; else desync();
}

// Brief word completed at this boundary? Oldest cursor = longest phrase wins.
static int completed(int *node) {
    if (!wlen) return -1;
    for (int i = 0; i < ncur; i++)
        if (nodes[cur[i]].brief >= 0) { *node = cur[i]; return nodes[cur[i]].brief; }
    return -1;
}

static int code_completed(void) {
    return (wlen && ccur >= 0) ? nodes[ccur].brief : -1;
}

static void after_space(void) {  // keep phrase cursors that can take a space
    int n = 0;
    for (int i = 0; i < ncur; i++) {
        int m = child(cur[i], 27);
        if (m && n < MAXCUR - 1) cur[n++] = m;
    }
    cur[n++] = ROOT_W;
    ncur = n; ccur = ROOT_C; wlen = 0; lost = 0;
    if (blen < (int)sizeof buf - 1) buf[blen++] = ' '; else reset_state();
}

static void replay(void) {       // rebuild cursors from buf after a backspace
    char tmp[sizeof buf];
    int len = blen;
    memcpy(tmp, buf, (size_t)len);
    reset_state();                 // still editing: don't show a held word yet
    for (int i = 0; i < len; i++) {
        if (tmp[i] == ' ') after_space(); else letter(tmp[i]);
    }
}

static long long now_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (long long)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

// One typed character (already mapped through the US layout).
static void typed(int c) {
    // A sentence mark is only an ending if a space or newline follows it
    //    ("government." vs "example.com").
    if (pending >= 0) {
        int b = pending;
        pending = -1;
        if (c == ' ' || c == '\n' || c == '\t' || c == '"' || c == ')') emit(b);
    }

    if (isalpha(c) || c == '\'') {
        if (!lost) letter(tolower(c));
        return;
    }
    if (c == '\b') {
        if (blen) { blen--; replay(); } else reset();
        return;
    }

    int node = -1, b = completed(&node), code = code_completed();
    // A completed phrase replaces the word held back for it; anything else
    // means no phrase is coming, so the held word is shown now.
    if (b >= 0 && strchr(words[b], ' ')) held = -1; else flush_held();
    if (code >= 0 && (c == ' ' || c == '\n' || c == '\t' || strchr(".,;:!?\")", c))) {
        reset();
        return;
    }
    if (c == ' ') {
        // Show the word now, even if it can start a phrase: with thousands of
        // phrases, waiting for the next word delayed most hints. A completed
        // phrase then replaces the pill.
        if (b >= 0) emit(b);
        after_space();
    } else if (c == '\n' || c == '\t' || c == '"' || c == ')' || c == '(') {
        if (b >= 0) emit(b);
        reset();
    } else if (strchr(".,;:!?", c)) {
        desync();
        pending = b;            // decided by the next key
    } else {
        desync();               // digits, -, _, /, = ...: code, paths, URLs
    }
}

// ---------------------------------------------------------------- key mapping

static const char *ROW_Q = "qwertyuiop", *ROW_A = "asdfghjkl", *ROW_Z = "zxcvbnm";

static int keychar(int code, int shift) {
    if (code >= KEY_Q && code <= KEY_P) return shift ? toupper(ROW_Q[code - KEY_Q]) : ROW_Q[code - KEY_Q];
    if (code >= KEY_A && code <= KEY_L) return shift ? toupper(ROW_A[code - KEY_A]) : ROW_A[code - KEY_A];
    if (code >= KEY_Z && code <= KEY_M) return shift ? toupper(ROW_Z[code - KEY_Z]) : ROW_Z[code - KEY_Z];
    switch (code) {
    case KEY_SPACE: return ' ';
    case KEY_ENTER: case KEY_KPENTER: return '\n';
    case KEY_TAB: return '\t';
    case KEY_BACKSPACE: return '\b';
    case KEY_APOSTROPHE: return shift ? '"' : '\'';
    case KEY_DOT: return shift ? '>' : '.';
    case KEY_COMMA: return shift ? '<' : ',';
    case KEY_SEMICOLON: return shift ? ':' : ';';
    case KEY_SLASH: return shift ? '?' : '/';
    case KEY_1: return shift ? '!' : '1';
    case KEY_9: return shift ? '(' : '9';
    case KEY_0: return shift ? ')' : '0';
    case KEY_MINUS: return shift ? '_' : '-';
    }
    if (code >= KEY_2 && code <= KEY_8) return '0';     // any digit/symbol
    return 0;                                          // arrows, Esc, F-keys...
}

static int shift_held, mod_held;      // bit per side

static void key_event(int code, int value) {
    int bit = 0;
    switch (code) {
    case KEY_LEFTSHIFT: case KEY_RIGHTSHIFT:
        bit = code == KEY_LEFTSHIFT ? 1 : 2;
        if (value) shift_held |= bit; else shift_held &= ~bit;
        return;
    case KEY_LEFTCTRL: case KEY_RIGHTCTRL: case KEY_LEFTALT:
    case KEY_RIGHTALT: case KEY_LEFTMETA: case KEY_RIGHTMETA:
        bit = 1 << (code & 15);
        if (value) mod_held |= bit; else mod_held &= ~bit;
        return;
    }
    if (value == 0) return;                            // key release
    if (mod_held) {
        pending = -1;
        reset();
        return;
    }
    int c = keychar(code, shift_held != 0);
    if (!c) { pending = -1; reset(); return; }
    typed(c);
}

// ---------------------------------------------------------------- test mode
// Each stdin line: "<gap-ms> <text>". Text is typed key by key with that gap.
// Escapes: \b backspace, \n enter, \x arrow key, \c mouse click, \w Ctrl+W.

static void test_mode(void) {
    char line[1024];
    reset();
    while (fgets(line, sizeof line, stdin)) {
        char *p;
        strtol(line, &p, 10);
        if (*p == ' ') p++;
        p[strcspn(p, "\n")] = 0;
        printf("> %s\n", p);
        fflush(stdout);
        for (; *p; p++) {
            int c = (unsigned char)*p;
            if (c == '\\' && p[1]) {
                p++;
                if (*p == 'b') c = '\b';
                else if (*p == 'n') c = '\n';
                else if (*p == 'x' || *p == 'c') { pending = -1; reset(); continue; }
                else if (*p == 'w') { reset(); continue; }   // Ctrl+W
            }
            if (c != '\b' && c != '\n' && c != '\t' && c != ' ' && !isalpha(c) && c != '\'' &&
                !strchr(".,;:!?\"()-_/0123456789", c)) { desync(); continue; }
            typed(c);
        }
        reset();
    }
}

// ---------------------------------------------------------------- devices

static int has_bit(const unsigned long *bits, int b) {
    return (bits[b / (8 * sizeof(long))] >> (b % (8 * sizeof(long)))) & 1;
}

static int kbd_fd = -1, ptr_fd[MAXPTR], nptr;

static void open_devices(void) {
    for (int i = 0; i < nptr; i++) close(ptr_fd[i]);
    nptr = 0;
    if (kbd_fd >= 0) { close(kbd_fd); kbd_fd = -1; }
    DIR *d = opendir("/dev/input");
    if (!d) return;
    struct dirent *e;
    while ((e = readdir(d))) {
        if (strncmp(e->d_name, "event", 5)) continue;
        char path[300], name[256] = "";
        snprintf(path, sizeof path, "/dev/input/%s", e->d_name);
        int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) continue;
        ioctl(fd, EVIOCGNAME(sizeof name), name);
        unsigned long keys[KEY_MAX / (8 * sizeof(long)) + 1] = {0};
        ioctl(fd, EVIOCGBIT(EV_KEY, sizeof keys), keys);
        if (!strcmp(name, KBD_NAME) && kbd_fd < 0) {
            kbd_fd = fd;
        } else if ((has_bit(keys, BTN_LEFT) || has_bit(keys, BTN_TOUCH)) && nptr < MAXPTR) {
            ptr_fd[nptr++] = fd;      // clicks move the text cursor: resync
        } else {
            close(fd);
        }
    }
    closedir(d);
}

// Keyboard layout from niri: only US typing is checked (Persian is skipped).
// Talks to niri's IPC socket directly (a `niri msg` child would cost ~17 MB).
static int layout_fd = -1, layout_idx;

static void start_layout_stream(void) {
    const char *sock = getenv("NIRI_SOCKET");
    if (!sock || strlen(sock) >= sizeof(((struct sockaddr_un *)0)->sun_path)) return;
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return;
    struct sockaddr_un a = { .sun_family = AF_UNIX };
    strcpy(a.sun_path, sock);
    static const char req[] = "\"EventStream\"\n";
    if (connect(fd, (struct sockaddr *)&a, sizeof a) || write(fd, req, sizeof req - 1) != (ssize_t)sizeof req - 1) {
        close(fd);
        return;
    }
    layout_fd = fd;
}

static void read_layout(void) {
    static char lb[65536];
    static size_t ll;
    ssize_t n = read(layout_fd, lb + ll, sizeof lb - 1 - ll);
    if (n <= 0) { close(layout_fd); layout_fd = -1; layout_idx = 0; return; }
    ll += (size_t)n;
    lb[ll] = 0;
    char *nl;
    while ((nl = strchr(lb, '\n'))) {
        *nl = 0;
        char *q;
        if (strstr(lb, "\"KeyboardLayoutSwitched\"") && (q = strstr(lb, "\"idx\":")))
            layout_idx = atoi(q + 6);
        else if (strstr(lb, "\"KeyboardLayoutsChanged\"") && (q = strstr(lb, "\"current_idx\":")))
            layout_idx = atoi(q + 14);
        size_t rest = ll - (size_t)(nl + 1 - lb);
        memmove(lb, nl + 1, rest + 1);
        ll = rest;
    }
    if (ll >= sizeof lb - 1) ll = 0;                    // runaway line: drop it
    if (layout_idx != 0) { pending = -1; reset(); }
}

int main(int argc, char **argv) {
    int test = argc > 1 && !strcmp(argv[1], "-t");
    static char d1[512];
    const char *home = getenv("HOME") ? getenv("HOME") : "";
    for (int i = 1 + test; i < argc && nfiles < MAXFILES; i++) files[nfiles++] = argv[i];
    if (!nfiles) {
        snprintf(d1, sizeof d1, "%s/.config/espanso/match/shorthand.yml", home);
        files[nfiles++] = d1;
    }
    if (load_briefs() <= 0) { fprintf(stderr, "gregg-watch: no briefs in %s\n", files[0]); return 1; }
    if (test) { test_mode(); return 0; }

    live = 1;
    signal(SIGPIPE, SIG_DFL);                           // shell gone: exit quietly
    reset();
    start_layout_stream();
    long long last_check = 0;
    for (;;) {
        if (kbd_fd < 0) open_devices();
        struct pollfd pf[2 + MAXPTR];
        int n = 0;
        if (kbd_fd >= 0) pf[n++] = (struct pollfd){ kbd_fd, POLLIN, 0 };
        int lay = -1;
        if (layout_fd >= 0) { lay = n; pf[n++] = (struct pollfd){ layout_fd, POLLIN, 0 }; }
        int p0 = n;
        for (int i = 0; i < nptr; i++) pf[n++] = (struct pollfd){ ptr_fd[i], POLLIN, 0 };
        poll(pf, (nfds_t)n, kbd_fd >= 0 ? 10000 : 2000);

        long long now = now_ms();
        if (now - last_check > 5000) {                  // a brief file edited?
            if (briefs_changed()) { load_briefs(); reset(); }
            if (layout_fd < 0) start_layout_stream();
            last_check = now;
        }
        if (lay >= 0 && pf[lay].revents) read_layout();
        for (int i = p0; i < n; i++) {
            if (!pf[i].revents) continue;
            struct input_event ev[32];
            ssize_t r;
            while ((r = read(pf[i].fd, ev, sizeof ev)) > 0)
                for (size_t j = 0; j < (size_t)r / sizeof *ev; j++)
                    if (ev[j].type == EV_KEY && ev[j].value == 1) { pending = -1; reset(); }
            if (r < 0 && errno == ENODEV) { close(kbd_fd); kbd_fd = -1; }  // replug: rescan all
        }
        if (kbd_fd >= 0 && pf[0].revents) {
            struct input_event ev[64];
            ssize_t r;
            while ((r = read(kbd_fd, ev, sizeof ev)) > 0)
                for (size_t j = 0; j < (size_t)r / sizeof *ev; j++)
                    if (ev[j].type == EV_KEY && layout_idx == 0)
                        key_event(ev[j].code, ev[j].value);
            if (r < 0 && errno != EAGAIN) { close(kbd_fd); kbd_fd = -1; }
        }
    }
}
