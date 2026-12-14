#!/usr/bin/env python3
"""brief: daily terminal practice for the espanso shorthand.

    brief            the menu
    brief today      straight into today's session
    brief type       straight into the type test (monkeytype style)
    brief --stats    print your progress and exit

It reads the live codes from ~/.config/espanso/dictionary.json
and orders them by how many keys each would have saved you in the prompts you
have typed, so you learn the most useful codes first. Progress is kept in
~/.local/share/brief/state.json.

Espanso is paused while this runs (and switched back on when it exits), so a
code you type here stays a code and the app can check it.
"""
import atexit
import collections
import curses
import datetime
import json
import locale
import os
import random
import re
import signal
import subprocess
import sys
import time

CFG = os.path.expanduser("~/.config/espanso")
DATA = os.environ.get("BRIEF_DATA") or os.path.expanduser("~/.local/share/brief")
STATE = os.path.join(DATA, "state.json")
CACHE = os.path.join(DATA, "cache.json")
HISTORY = os.path.expanduser("~/.claude/history.jsonl")
ESPANSO = os.path.expanduser("~/.local/bin/espanso")

INTERVAL = [0, 1, 2, 4, 8, 16, 35, 90]     # days until the next review, by box
KNOWN = 4                                   # from this box on, a code counts as known
NEW_PER_DAY = 12
REVIEW_CAP = 60
SPRINT_SECONDS = 60
COMMON_WORDS = 600        # practice sentences use only your most-typed words
CACHE_VERSION = 3
TYPE_SECONDS = (15, 30, 60)
TYPE_TOP = (100, 250, 500)
JUNK = {"https", "http", "www", "com", "html", "png", "jpg", "px"}


# ---------------------------------------------------------------- data

def words_of(text):
    return re.findall(r"[a-z]+(?:'[a-z]+)?", text.lower())


def real_words():
    """Spellings a dictionary knows, so slips (theh, eb) never count as words."""
    path = CFG + "/theory/data/cmudict.dict"
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", errors="ignore") as f:
        return {line.split(" ", 1)[0] for line in f if line[:1].isalpha() and "(" not in line.split(" ", 1)[0]}


def blocked_words():
    path = CFG + "/theory/blocked-codes.txt"
    if not os.path.exists(path):
        return set()
    return {w for line in open(path) for w in re.findall(r"[a-z]+", line.split("#")[0].lower())}


def build_cache(table):
    """How often you typed each word and coded phrase, and sentences of yours made only of
    your most-typed words (no rare words, no slips) to practise on."""
    phrases = {w for w in table if " " in w}
    longest = max((len(p.split()) for p in phrases), default=1)
    count, every, total, candidates, seen = collections.Counter(), collections.Counter(), 0, [], set()
    if os.path.exists(HISTORY):
        for line in open(HISTORY, encoding="utf-8", errors="ignore"):
            try:
                text = json.loads(line).get("display", "")
            except ValueError:
                continue
            text = re.sub(r"\[(Pasted text|Image)[^\]]*\]", "", text)
            if not text.strip() or text.startswith("/") or len(text) > 1500 or text in seen:
                continue
            seen.add(text)
            total += len(text) + 1
            for sent in re.split(r"[.?!\n;:()\[\]\"]+", text):
                ws = words_of(sent)
                every.update(ws)
                for i, w in enumerate(ws):
                    if w in table:
                        count[w] += 1
                    for n in range(2, min(longest, len(ws) - i) + 1):
                        p = " ".join(ws[i:i + n])
                        if p in phrases:
                            count[p] += 1
                clean = " ".join(sent.split()).strip(" ,-")
                if 6 <= len(ws) <= 18 and re.fullmatch(r"[A-Za-z' ,-]+", clean):
                    candidates.append(clean)
    # Your vocabulary, most typed first: real words (or ones with a code), never Finglish or URL bits.
    real, blocked = real_words(), blocked_words()
    vocab = [w for w, _ in every.most_common()
             if (len(w) > 1 or w in ("a", "i")) and w not in blocked and w not in JUNK
             and (w in table or real is None or w in real)]
    common = set(vocab[:COMMON_WORDS])
    sentences = []
    for s in dict.fromkeys(candidates):
        ws = words_of(s)
        if all(w in common for w in ws) and sum(w in table for w in ws) >= 3:
            sentences.append(s)
    random.Random(7).shuffle(sentences)
    return {"count": dict(count), "total": total, "sentences": sentences[:2000],
            "vocab": [[w, every[w]] for w in vocab[:max(TYPE_TOP)]]}


def load_dictionary():
    """code -> (word, kind) from dictionary.json, written by build_gregg.py."""
    path = CFG + "/dictionary.json"
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {c: (e["word"], e["kind"]) for c, e in json.load(f)["codes"].items()}


def stamp():
    parts = [CACHE_VERSION, COMMON_WORDS]
    for p in (HISTORY, CFG + "/dictionary.json"):
        if os.path.exists(p):
            s = os.stat(p)
            parts.append([int(s.st_mtime) // 86400 if p == HISTORY else int(s.st_mtime), 0 if p == HISTORY else s.st_size])
    return parts


class Book:
    """The live codes, ordered by how much each is worth to you."""

    def __init__(self):
        entries = load_dictionary()
        self.expand = {c: w for c, (w, _) in entries.items()}  # code -> text
        self.code = {}                                         # word or phrase (lowercase) -> code
        for rule_pass in (True, False):                        # a hand code wins over a rule code
            for c, (w, kind) in entries.items():
                if (kind == "rule") == rule_pass:
                    self.code[w.lower()] = c
        self.is_brief = {w.lower() for w, kind in entries.values() if kind != "rule"}
        cache = None
        if os.path.exists(CACHE):
            try:
                cache = json.load(open(CACHE))
            except ValueError:
                cache = None
        if not cache or cache.get("stamp") != stamp():
            cache = build_cache(self.code)
            cache["stamp"] = stamp()
            os.makedirs(DATA, exist_ok=True)
            json.dump(cache, open(CACHE, "w"))
        self.count = cache["count"]
        self.total = max(cache["total"], 1)
        self.sentences = cache["sentences"]
        self.vocab = [w for w, _ in cache.get("vocab", [])]
        if len(self.sentences) < 20 and os.path.exists(CFG + "/practice/passages.txt"):
            for line in open(CFG + "/practice/passages.txt"):
                self.sentences += [s.strip() for s in re.split(r"[.?!]", line) if len(s.split()) >= 7]
        # The course: codes you would actually use, most keys saved first; then the other briefs.
        used = [w for w in self.code if self.count.get(w, 0) >= 2]
        used.sort(key=lambda w: (-self.value(w), w))
        rest = sorted(w for w in self.is_brief if self.count.get(w, 0) < 2)
        self.course = used + rest

    def top_words(self, n):
        """Your n most-typed words, for the type test."""
        return self.vocab[:n] or self.course[:n]

    def value(self, w):
        return self.count.get(w, 0) * (len(w) - len(self.code[w]))

    def best(self, words):
        """Fewest keys for a list of words: [(code or word, how many words it covers)]."""
        out, i = [], 0
        while i < len(words):
            for n in range(min(6, len(words) - i), 0, -1):
                p = " ".join(words[i:i + n])
                if p in self.code:
                    out.append((self.code[p], n))
                    break
            else:
                n = 1
                out.append((words[i], 1))
            i += n
        return out


# ---------------------------------------------------------------- progress

def today():
    return datetime.date.today().toordinal()


class Progress:
    def __init__(self):
        self.d = {"items": {}, "days": {}, "best_sprint": 0, "front": []}
        if os.path.exists(STATE):
            try:
                self.d.update(json.load(open(STATE)))
            except ValueError:
                os.replace(STATE, STATE + ".broken")
        self.items = self.d["items"]

    def save(self):
        os.makedirs(DATA, exist_ok=True)
        tmp = STATE + ".tmp"
        json.dump(self.d, open(tmp, "w"))
        os.replace(tmp, STATE)

    def day(self):
        d = self.d["days"].setdefault(str(today()), {})
        for k in ("right", "wrong", "new", "sprint", "sentences", "type"):
            d.setdefault(k, 0)
        return d

    def box(self, w):
        return self.items.get(w, {}).get("box", 0)

    def grade(self, w, ok, fast=True, first_sight=False):
        it = self.items.setdefault(w, {"box": 0, "seen": 0, "wrong": 0})
        new = it["seen"] == 0
        it["seen"] += 1
        if ok:
            self.day()["right"] += 1
            if first_sight:
                it["box"] = KNOWN                     # you knew it without being shown
            elif fast or it["box"] == 0:
                it["box"] = min(it["box"] + 1, len(INTERVAL) - 1)
            else:
                it["box"] = max(it["box"], 1)         # right but slow: stays where it is
        else:
            self.day()["wrong"] += 1
            it["wrong"] += 1
            it["box"] = 1
        if new:
            self.day()["new"] += 1
        it["due"] = today() + (INTERVAL[it["box"]] if ok and (fast or first_sight) else 1)
        if w in self.d["front"]:
            self.d["front"].remove(w)
        self.save()

    def due(self, book):
        t = today()
        ws = [w for w, it in self.items.items() if w in book.code and it.get("due", 0) <= t]
        ws.sort(key=lambda w: (self.items[w]["box"], -book.value(w)))
        return ws

    def fresh(self, book, n):
        front = [w for w in self.d["front"] if w in book.code and w not in self.items]
        rest = (w for w in book.course if w not in self.items and w not in front)
        out = front[:n]
        for w in rest:
            if len(out) >= n:
                break
            out.append(w)
        return out

    def weak(self, book, n=20):
        ws = [w for w, it in self.items.items() if w in book.code and it["wrong"] > 0]
        ws.sort(key=lambda w: (-self.items[w]["wrong"] / self.items[w]["seen"], self.items[w]["box"]))
        return ws[:n]

    def streak(self):
        days = {int(d) for d, v in self.d["days"].items()
                if v.get("right", 0) + v.get("wrong", 0) + v.get("sentences", 0) + v.get("type", 0) > 0}
        t, n = today(), 0
        if t not in days:
            t -= 1                                    # today not done yet: the streak still stands
        while t in days:
            n, t = n + 1, t - 1
        return n

    def summary(self, book):
        known = [w for w in book.course if self.box(w) >= KNOWN]
        learning = [w for w in book.course if 0 < self.box(w) < KNOWN]
        unlocked = sum(book.value(w) for w in known) / book.total
        possible = sum(book.value(w) for w in book.course) / book.total
        return {"known": len(known), "learning": len(learning), "course": len(book.course),
                "unlocked": unlocked, "possible": possible, "streak": self.streak(),
                "due": len(self.due(book)), "best_sprint": self.d["best_sprint"]}


# ---------------------------------------------------------------- espanso

class Pause:
    """Expansions off while practising, back on at exit (also on Ctrl+C, a closed terminal, a crash)."""

    def __init__(self):
        self.on = self.fake = False

    def start(self):
        if os.environ.get("BRIEF_PAUSE") in ("fake", "off"):      # for testing the app itself
            self.fake = os.environ["BRIEF_PAUSE"] == "fake"
            return
        if os.access(ESPANSO, os.X_OK):
            try:
                self.on = subprocess.run([ESPANSO, "cmd", "disable"], capture_output=True, timeout=5).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                self.on = False
        if self.on:
            atexit.register(self.stop)
            for sig in (signal.SIGTERM, signal.SIGHUP):
                signal.signal(sig, lambda *_: sys.exit(0))

    def stop(self):
        if self.on:
            self.on = False
            try:
                subprocess.run([ESPANSO, "cmd", "enable"], capture_output=True, timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass


# ---------------------------------------------------------------- screen

class Back(Exception):
    """Esc: leave the drill."""


class TimeUp(Exception):
    pass


class UI:
    def __init__(self, scr, paused):
        self.scr, self.paused = scr, paused
        curses.curs_set(0)
        curses.use_default_colors()
        for i, c in enumerate((curses.COLOR_GREEN, curses.COLOR_RED, curses.COLOR_YELLOW, curses.COLOR_CYAN), 1):
            curses.init_pair(i, c, -1)
        self.GOOD, self.BAD, self.WARN, self.ACC = (curses.color_pair(i) for i in (1, 2, 3, 4))
        self.DIM, self.BOLD = curses.A_DIM, curses.A_BOLD

    def put(self, y, x, text, attr=0):
        h, w = self.scr.getmaxyx()
        if 0 <= y < h and x < w - 1:
            try:
                self.scr.addstr(y, max(x, 0), text[:max(w - 1 - max(x, 0), 0)], attr)
            except curses.error:
                pass

    def center(self, y, text, attr=0):
        self.put(y, (self.scr.getmaxyx()[1] - len(text)) // 2, text, attr)

    def frame(self, title, right="", hint=""):
        self.scr.erase()
        h, w = self.scr.getmaxyx()
        self.put(0, 2, "brief", self.BOLD | self.ACC)
        self.put(0, 9, title, self.BOLD)
        note = right or ("espanso paused" if self.paused else "espanso is ON: codes will expand here")
        self.put(0, w - len(note) - 2, note, self.DIM if self.paused or right else self.WARN)
        self.put(h - 1, 2, hint, self.DIM)
        return h, w

    def key(self, timeout=None):
        """A typed character, or BS / CLEAR / ENTER / TAB / ESC; None when the wait runs out."""
        self.scr.timeout(-1 if timeout is None else timeout)
        try:
            k = self.scr.get_wch()
        except curses.error:
            return None
        except KeyboardInterrupt:
            raise Back
        if k in (curses.KEY_BACKSPACE, "\x7f"):
            return "BS"
        if k in ("\x08", "\x17", "\x15"):
            return "CLEAR"
        if k in ("\n", "\r", curses.KEY_ENTER):
            return "ENTER"
        if k == "\t":
            return "TAB"
        if k == "\x1b":
            raise Back
        if isinstance(k, str) and k.isprintable():
            return k
        return None

    def wait(self, hint="any key to go on"):
        h, _ = self.scr.getmaxyx()
        self.center(h - 3, hint, self.DIM)
        self.scr.refresh()
        while self.key() is None:
            pass


def ask(ui, book, word, title, right="", show=False, note="", deadline=None, fix=True):
    """Show a word, read its code. Returns (correct, seconds, peeked)."""
    code, buf, peek, wrong, start = book.code[word], "", show, False, time.time()
    while True:
        h, w = ui.frame(title, right, "Space checks it · Tab shows the code · Esc leaves" if ui.paused
                        else "Tab shows the code · Esc leaves")
        y = h // 2 - 3
        ui.center(y, word, ui.BOLD)
        if note:
            ui.center(y - 2, note, ui.DIM)
        if peek or wrong:
            ui.center(y + 2, code, ui.WARN | ui.BOLD)
            ui.center(y + 3, "type it" if not wrong else "not quite: type this", ui.DIM)
        ok_so_far = code.startswith(buf)
        ui.center(y + 5, "> " + buf + "_", (0 if ok_so_far else ui.BAD) | ui.BOLD)
        if deadline:
            left = max(0, int(deadline - time.time()))
            ui.put(1, w - 6, f"{left:3d}s", ui.ACC)
        ui.scr.refresh()
        k = ui.key(200 if deadline else None)
        if deadline and time.time() >= deadline:
            raise TimeUp
        if k is None:
            continue
        if k == "BS":
            buf = buf[:-1]
        elif k == "CLEAR":
            buf = ""
        elif k == "TAB":
            peek = True
        elif k in (" ", "ENTER") or (not ui.paused and buf + k == code):
            if k not in (" ", "ENTER"):
                buf += k
            if not buf:
                continue
            if buf == code:
                return (not wrong and not (peek and not show)), time.time() - start, peek
            if not fix:
                return False, time.time() - start, peek
            wrong, buf = True, ""
        elif len(k) == 1:
            buf += k


def quick(code):
    return 2.5 + 0.3 * len(code)


def run_cards(ui, book, prog, cards, title):
    """cards: [(word, 'new' | 'review')]. Missed ones come back a few cards later."""
    queue, done, total = collections.deque(cards), 0, len(cards)
    while queue:
        word, kind = queue.popleft()
        right = f"{min(done + 1, total)}/{total}"
        if kind == "new":
            ok, secs, peeked = ask(ui, book, word, title, right, note="new: do you already know it? Tab if not")
            if ok and not peeked:
                prog.grade(word, True, first_sight=True)
            else:
                for i in range(2):
                    ask(ui, book, word, title, right, show=True, note=f"learn it ({i + 1}/2)")
                prog.grade(word, False)
                queue.insert(min(4, len(queue)), (word, "again"))
        else:
            ok, secs, _ = ask(ui, book, word, title, right, note="again" if kind == "again" else "")
            if kind == "review":
                prog.grade(word, ok, fast=secs <= quick(book.code[word]))
            if not ok:
                queue.insert(min(4, len(queue)), (word, "again"))
        if kind != "again":
            done += 1
    return total


def sprint(ui, book, prog):
    pool = [w for w in prog.items if w in book.code and prog.box(w) >= 2] or [w for w in prog.items if w in book.code]
    if len(pool) < 5:
        pool = book.course[:30]
    weights = [1 + book.value(w) ** 0.5 for w in pool]
    end, right, wrong, last = time.time() + SPRINT_SECONDS, 0, 0, ""
    try:
        while True:
            word = random.choices(pool, weights)[0]
            ok, _, _ = ask(ui, book, word, "Sprint", f"{right} right", note=last, deadline=end, fix=False)
            if ok:
                right, last = right + 1, ""
            else:
                wrong, last = wrong + 1, f"{word} = {book.code[word]}"
                if word in prog.items:
                    prog.items[word]["wrong"] += 1
                    prog.items[word]["box"] = max(1, prog.items[word]["box"] - 1)
                    prog.items[word]["due"] = today()
    except TimeUp:
        pass
    per_min = round(right * 60 / SPRINT_SECONDS)
    best = prog.d["best_sprint"]
    prog.d["best_sprint"] = max(best, per_min)
    prog.day()["sprint"] = max(prog.day()["sprint"], per_min)
    prog.save()
    h, _ = ui.frame("Sprint")
    ui.center(h // 2 - 2, f"{per_min} codes a minute", ui.BOLD | ui.GOOD)
    ui.center(h // 2, f"{right} right, {wrong} wrong" + (f" · best so far {best}" if best else ""))
    if per_min > best and best:
        ui.center(h // 2 + 2, "new best", ui.ACC | ui.BOLD)
    ui.wait()


def sentence(ui, book, prog, text):
    """Type a real sentence of yours with codes. The app expands them itself and scores the keys."""
    target = words_of(text)
    pos, buf, keys, slips, flash, typed, hinted = 0, "", 0, 0, "", [], set()
    start = None
    while pos < len(target):
        show = prog.d.get("sentence_codes", False)
        live = wpm_of(target[:pos], start)
        h, w = ui.frame("Sentence", f"{live} wpm · {keys} keys" if start else f"{keys} keys",
                        "Space after each code or word · Enter " + ("hides" if show else "shows") +
                        " the codes · Tab shows the next one · Esc leaves")
        # The codes for the rest of the sentence, phrases first, as the best typing would use them.
        ahead, i = {}, pos
        for c, n in book.best(target[pos:]):
            if c != target[i]:
                ahead[i] = c
            i += n
        y, x, width = 3, 4, max(20, w - 8)
        for i, word in enumerate(target):
            if x + len(word) > 4 + width:
                y, x = y + 2, 4
            attr = ui.GOOD if i < pos else (ui.BOLD | curses.A_UNDERLINE if i == pos else 0)
            ui.put(y, x, word, attr)
            if i >= pos and (show and i in ahead or i in hinted):
                ui.put(y + 1, x, ahead.get(i) or book.best(target[i:])[0][0], ui.WARN if i in hinted else ui.ACC | ui.DIM)
            x += len(word) + 1
        ui.put(y + 3, 4, "> " + buf + "_", ui.BOLD)
        if flash:
            ui.put(y + 5, 4, flash, ui.BAD)
        ui.scr.refresh()
        k = ui.key(500 if start else None)
        if k is None:
            continue
        if start is None and len(k) == 1 and not k.isspace():
            start = time.time()
        if k == "BS":
            buf = buf[:-1]
        elif k == "CLEAR":
            buf = ""
        elif k == "TAB":
            hinted.add(pos)
        elif k == "ENTER":
            prog.d["sentence_codes"] = not show          # remembered for next time
            prog.save()
        elif k == " ":
            if not buf:
                continue
            tok = buf.lower()
            out = words_of(book.expand[tok]) if tok in book.expand else [tok]
            if out == target[pos:pos + len(out)]:
                keys += len(buf) + 1
                typed.append((pos, len(out), tok in book.expand, pos in hinted))
                pos, buf, flash = pos + len(out), "", ""
            else:
                slips += 1
                flash = f"{buf} gives “{' '.join(out)}”" if tok in book.expand else f"“{buf}” is not the next word"
                buf = ""
        elif k and len(k) == 1 and not k.isspace():
            buf += k
    speed = wpm_of(target, start)
    recent = prog.d.setdefault("sentence_wpm", [])
    recent.append(speed)
    del recent[:-20]
    full = sum(len(x) + 1 for x in target)
    best = sum(len(c) + 1 for c, _ in book.best(target))
    missed = []                                              # typed in full (or hinted) though a code exists
    for start, n, coded, hint in typed:
        if (not coded or hint) and n == 1 and target[start] in book.code:
            missed.append(target[start])
    i = 0
    for c, n in book.best(target):                           # phrases you typed word by word
        if n > 1 and not any(s == i and m == n for s, m, _, _ in typed):
            missed.append(" ".join(target[i:i + n]))
        i += n
    for wd in dict.fromkeys(missed):
        if wd in prog.items:
            prog.items[wd]["box"], prog.items[wd]["due"] = 1, today()
            prog.items[wd]["wrong"] += 1
        elif wd not in prog.d["front"]:
            prog.d["front"].insert(0, wd)
    prog.day()["sentences"] += 1
    prog.save()
    h, w = ui.frame("Sentence")
    ui.center(1, f"{speed} wpm" + (f"  ·  your last {len(recent)}: {round(sum(recent) / len(recent))} on average"
                                   if len(recent) > 1 else ""), ui.BOLD | ui.GOOD)
    ui.center(2, f"{keys} keys · in full {full} · best possible {best}", ui.BOLD)
    got, could = full - keys, max(full - best, 1)
    ui.center(4, f"you saved {got * 100 // full}% of the keys, {max(got, 0) * 100 // could}% of what the codes allow",
              ui.GOOD if got * 2 >= could else ui.WARN)
    if slips:
        ui.center(5, f"{slips} slip{'s' if slips > 1 else ''}", ui.DIM)
    shown = list(dict.fromkeys(missed))[:max(h - 12, 3)]
    if shown:
        ui.center(7, "codes you did not use (they come up next in your drills):", ui.DIM)
        for j, wd in enumerate(shown):
            ui.center(8 + j, f"{wd}  =  {book.code[wd]}", ui.WARN)
    else:
        ui.center(7, "every code used", ui.GOOD)
    ui.wait()


def sentences(ui, book, prog, n=3):
    pool = book.sentences
    if not pool:
        return
    for text in random.sample(pool, min(n, len(pool))):
        sentence(ui, book, prog, text)


# ---------------------------------------------------------------- type test

def wpm_of(words, start):
    """Words a minute as typing tests count them: every 5 characters of finished text
    (spaces included) is one word, whatever keys you pressed to get it."""
    if not start or not words:
        return 0
    secs = max(time.time() - start, 1)
    return round(sum(len(w) + 1 for w in words) / 5 * 60 / secs)


def type_check(book, words, pos, buf):
    """What typing buf then Space does at words[pos]: (status, how many words it covers).
    status: code (a code gave the word), plain (a word with no code, typed out),
    full (typed out though it has a code), wrong."""
    tok = buf.lower()
    out = words_of(book.expand[tok]) if tok in book.expand else [tok]
    if not out or out != words[pos:pos + len(out)]:
        return "wrong", 1
    if tok in book.expand:
        return "code", len(out)
    return ("full" if words[pos] in book.code else "plain"), 1


def type_score(words, done, keys, secs):
    """done: [(pos, n, status, keys for that entry)]. Monkeytype-style numbers."""
    right = [(p, n) for p, n, st, _ in done if st != "wrong"]
    chars = sum(len(words[i]) + 1 for p, n in right for i in range(p, p + n))
    used = sum(k for _, _, st, k in done if st != "wrong")
    return {"wpm": round(chars / 5 * 60 / secs) if secs else 0,
            "raw": round(keys * 60 / secs) if secs else 0,
            "acc": round(100 * len(right) / len(done)) if done else 0,
            "saved": round(100 * (chars - used) / chars) if chars else 0,
            "codes": sum(1 for *_, st, _ in done if st == "code"),
            "full": sum(1 for *_, st, _ in done if st == "full"),
            "wrong": sum(1 for *_, st, _ in done if st == "wrong")}


def type_test(ui, book, prog):
    """Monkeytype style: a stream of your most-typed words. Type each one's code (or the word,
    if it has none) and Space. The clock starts on your first key."""
    cfg = prog.d.setdefault("type_cfg", {"secs": 30, "top": 250, "hints": False})
    while True:
        pool = book.top_words(cfg["top"])
        words, last = [], None
        while len(words) < 400:
            w = random.choice(pool)
            if w != last:
                words.append(w)
                last = w
        pos, buf, keys, done, start = 0, "", 0, [], None
        status = {}
        restart = False
        while True:
            now = time.time()
            if start and now - start >= cfg["secs"]:
                break
            sofar = [words[i] for p, n, st, _ in done if st != "wrong" for i in range(p, p + n)]
            h, w = ui.frame("Type", f"{wpm_of(sofar, start)} wpm · {cfg['secs'] - int(now - start)}s"
                            if start else "type to start",
                            "Space after each code · Enter shows codes · Tab restarts · Esc leaves")
            if not start:
                opts = "   ".join(f"[{i}] {s}s" + ("*" if s == cfg["secs"] else "") for i, s in enumerate(TYPE_SECONDS, 1))
                opts += "    " + "   ".join(f"[{i}] top {t}" + ("*" if t == cfg["top"] else "")
                                            for i, t in enumerate(TYPE_TOP, 4))
                ui.center(2, opts, ui.DIM)
            width = max(20, min(w - 8, 72))
            lines, cur, line_of = [], [], {}
            x = 0
            for i, word in enumerate(words):
                if cur and x + len(word) > width:
                    lines.append(cur)
                    cur, x = [], 0
                cur.append(i)
                line_of[i] = len(lines)
                x += len(word) + 1
            lines.append(cur)
            top_line = max(0, line_of[min(pos, len(words) - 1)] - 1)
            y0 = h // 2 - 4
            x0 = (w - width) // 2
            for row, line in enumerate(lines[top_line:top_line + 3]):
                x, y = x0, y0 + row * 3
                for i in line:
                    word = words[i]
                    st = status.get(i)
                    attr = {"code": ui.GOOD, "plain": ui.GOOD, "full": ui.WARN, "wrong": ui.BAD}.get(st, 0)
                    if i == pos:
                        attr = ui.BOLD | curses.A_UNDERLINE
                    elif st is None:
                        attr = ui.DIM
                    ui.put(y, x, word, attr)
                    if cfg["hints"] and i >= pos and word in book.code:
                        ui.put(y + 1, x, book.code[word], ui.ACC | ui.DIM)
                    x += len(word) + 1
            want = book.best(words[pos:pos + 6])[0][0]
            ok = any(s.startswith(buf.lower()) for s in (want, book.code.get(words[pos], ""), words[pos]))
            ui.put(y0 + 10, x0, "> " + buf + "_", (0 if ok else ui.BAD) | ui.BOLD)
            ui.scr.refresh()
            k = ui.key(100 if start else None)
            if k is None:
                continue
            if k == "TAB":
                restart = True
                break
            if k == "ENTER":
                cfg["hints"] = not cfg["hints"]
                continue
            if not start and k in "123456" and len(k) == 1:
                i = int(k)
                if i <= 3:
                    cfg["secs"] = TYPE_SECONDS[i - 1]
                else:
                    cfg["top"] = TYPE_TOP[i - 4]
                    restart = True
                    break
                continue
            if not start and k not in ("BS", "CLEAR", " "):
                start = time.time()
            if k == "BS":
                buf = buf[:-1]
                keys += 1
            elif k == "CLEAR":
                buf = ""
            elif k == " ":
                if not buf:
                    continue
                keys += 1
                st, n = type_check(book, words, pos, buf)
                for i in range(pos, pos + n):
                    status[i] = st
                done.append((pos, n, st, len(buf) + 1))
                pos, buf = pos + n, ""
            elif len(k) == 1 and (k.isalpha() or k == "'"):
                buf += k
                keys += 1
        if restart:
            continue
        r = type_score(words, done, keys, cfg["secs"])
        missed = list(dict.fromkeys(words[p] for p, n, st, _ in done if st in ("full", "wrong") and words[p] in book.code))
        for wd in missed:
            if wd in prog.items:
                prog.items[wd]["box"], prog.items[wd]["due"] = 1, today()
                prog.items[wd]["wrong"] += 1
            elif wd not in prog.d["front"]:
                prog.d["front"].insert(0, wd)
        key = f"{cfg['secs']}s top {cfg['top']}"
        bests = prog.d.setdefault("type_best", {})
        old = bests.get(key, 0)
        if done:
            bests[key] = max(old, r["wpm"])
            prog.day()["type"] += 1
        prog.save()
        h, w = ui.frame("Type", key, "Tab goes again · any other key leaves")
        ui.center(h // 2 - 6, f"{r['wpm']} wpm", ui.BOLD | ui.GOOD)
        ui.center(h // 2 - 4, f"accuracy {r['acc']}% · {r['raw']} keys a minute · {r['saved']}% of the keys saved")
        ui.center(h // 2 - 3, f"{r['codes']} codes used · {r['full']} typed out in full · {r['wrong']} wrong", ui.DIM)
        if old and r["wpm"] > old:
            ui.center(h // 2 - 1, f"new best (was {old})", ui.ACC | ui.BOLD)
        elif old:
            ui.center(h // 2 - 1, f"best {old}", ui.DIM)
        if missed:
            ui.center(h // 2 + 1, "learn these (they come up next in your drills):", ui.DIM)
            for j, wd in enumerate(missed[:max(h // 2 - 4, 3)]):
                ui.center(h // 2 + 2 + j, f"{wd}  =  {book.code[wd]}", ui.WARN)
        ui.scr.refresh()
        k = ui.key()
        while k is None:
            k = ui.key()
        if k != "TAB":
            return


def progress_lines(book, prog):
    s = prog.summary(book)
    out = [f"streak            {s['streak']} day{'s' if s['streak'] != 1 else ''}",
           f"codes known       {s['known']}   (learning {s['learning']}, course of {s['course']})",
           f"keys you save     {s['unlocked']:.1%} of your typing with the codes you know",
           f"                  {s['possible']:.1%} when you know the whole course",
           f"due for review    {s['due']}",
           f"best sprint       {s['best_sprint']} codes a minute"]
    recent = prog.d.get("sentence_wpm", [])
    if recent:
        out.append(f"sentences         {round(sum(recent) / len(recent))} wpm on average (last {len(recent)})")
    for k, v in sorted(prog.d.get("type_best", {}).items()):
        out.append(f"best type test    {v} wpm   ({k})")
    out += ["", "last 14 days (answers a day):"]
    t = today()
    row = [prog.d["days"].get(str(d), {}) for d in range(t - 13, t + 1)]
    counts = [v.get("right", 0) + v.get("wrong", 0) for v in row]
    top = max(counts + [1])
    out.append("  " + " ".join("▁▂▃▄▅▆▇█"[min(7, c * 8 // (top + 1))] if c else "·" for c in counts))
    out.append("  " + " ".join(datetime.date.fromordinal(d).strftime("%a")[0] for d in range(t - 13, t + 1)))
    return out


def show_progress(ui, book, prog):
    h, _ = ui.frame("Progress")
    for i, line in enumerate(progress_lines(book, prog)):
        ui.put(3 + i, 6, line)
    ui.wait()


def session(ui, book, prog):
    """The daily routine: what is due, some new codes, a sprint, two sentences. About ten minutes."""
    due = prog.due(book)[:REVIEW_CAP]
    left = max(0, NEW_PER_DAY - prog.day()["new"])
    new = prog.fresh(book, left if len(due) < 80 else 0)
    cards = [(w, "review") for w in due] + [(w, "new") for w in new]
    h, _ = ui.frame("Today")
    ui.center(h // 2 - 3, f"{len(due)} to review · {len(new)} new · a {SPRINT_SECONDS}-second sprint · 2 sentences", ui.BOLD)
    ui.center(h // 2 - 1, "Esc at any point saves and leaves", ui.DIM)
    ui.wait("any key to start")
    if cards:
        run_cards(ui, book, prog, cards, "Today")
    sprint(ui, book, prog)
    sentences(ui, book, prog, 2)
    h, _ = ui.frame("Today")
    ui.center(h // 2 - 4, "done for today", ui.GOOD | ui.BOLD)
    for i, line in enumerate(progress_lines(book, prog)[:4]):
        ui.center(h // 2 - 2 + i, line.strip())
    ui.wait()


def menu(ui, book, prog):
    items = [("t", "Today's session", "review, new codes, a sprint, two sentences", session),
             ("n", "New codes", "learn the next ones in your course",
              lambda u, b, p: run_cards(u, b, p, [(w, "new") for w in p.fresh(b, NEW_PER_DAY)], "New codes")),
             ("r", "Review", "the codes that are due",
              lambda u, b, p: run_cards(u, b, p, [(w, "review") for w in p.due(b)[:REVIEW_CAP]], "Review")),
             ("s", "Sprint", f"as many codes as you can in {SPRINT_SECONDS} seconds", sprint),
             ("e", "Sentences", "your own sentences, typed with codes", sentences),
             ("m", "Type test", "monkeytype style: your most-typed words against the clock", type_test),
             ("w", "Weak spots", "the codes you miss most",
              lambda u, b, p: run_cards(u, b, p, [(w, "review") for w in p.weak(b)], "Weak spots")),
             ("p", "Progress", "", show_progress)]
    while True:
        s = prog.summary(book)
        h, w = ui.frame("", hint="press a letter · q quits")
        ui.put(2, 4, f"streak {s['streak']} · {s['known']} codes known · {s['due']} due · "
                     f"saving {s['unlocked']:.1%} of {s['possible']:.1%}", ui.DIM)
        for i, (k, name, about, _) in enumerate(items):
            ui.put(4 + i * 2, 6, k, ui.ACC | ui.BOLD)
            ui.put(4 + i * 2, 10, name, ui.BOLD)
            ui.put(4 + i * 2, 30, about, ui.DIM)
        ui.scr.refresh()
        try:
            k = ui.key()
        except Back:
            return
        if k == "q":
            return
        for key, _, _, fn in items:
            if k == key:
                try:
                    fn(ui, book, prog)
                except Back:
                    prog.save()


def selftest():
    book, prog = Book(), Progress()
    prog.d, prog.items = {"items": {}, "days": {}, "best_sprint": 0, "front": []}, {}
    prog.save = lambda: None
    assert book.code["the"] == "t" and book.expand["inh"] == "in the", "codes not loaded"
    assert book.code["don't"] == "dnt" and book.code["and"] == "n"
    first = prog.fresh(book, 5)
    assert len(first) == 5 and book.value(first[0]) >= book.value(first[4])
    prog.grade(first[0], True, first_sight=True)
    assert prog.box(first[0]) == KNOWN and prog.items[first[0]]["due"] == today() + INTERVAL[KNOWN]
    prog.grade(first[1], False)
    assert prog.box(first[1]) == 1 and first[1] in prog.due(book) + [first[1]]
    prog.items[first[1]]["due"] = today()
    assert prog.due(book) == [first[1]]
    prog.grade(first[1], True, fast=True)
    assert prog.box(first[1]) == 2 and prog.streak() == 1
    best = book.best(words_of("I want you to update the page in the morning"))
    assert best[0] == ("iwy", 4), best
    assert sum(n for _, n in best) == 10
    assert first[0] not in prog.fresh(book, 5)
    ws = words_of("I want you to create the page")
    assert type_check(book, ws, 0, "iwy") == ("code", 4)
    assert type_check(book, ws, 4, book.code["create"]) == ("code", 1)
    assert type_check(book, ws, 4, "create") == ("full", 1)
    assert type_check(book, ws, 5, "the") == ("full", 1)          # the = t
    assert type_check(book, ["it", "is"], 1, "is") == ("plain" if "is" not in book.code else "full", 1)
    assert type_check(book, ws, 6, "zzz") == ("wrong", 1)
    sc = type_score(ws, [(0, 4, "code", 4), (4, 1, "full", 7), (5, 1, "plain", 4), (6, 1, "wrong", 4)], 20, 60)
    assert sc["acc"] == 75 and sc["codes"] == 1 and sc["wrong"] == 1, sc
    assert book.top_words(5), "no vocabulary"
    print("selftest ok:", len(book.course), "codes in the course,", len(book.sentences), "sentences,",
          "first five:", ", ".join(f"{w}={book.code[w]}" for w in first))
    print("top words:", " ".join(book.top_words(30)))
    print("\n".join(progress_lines(book, prog)))


def main():
    locale.setlocale(locale.LC_ALL, "")
    if "--selftest" in sys.argv:
        return selftest()
    book, prog = Book(), Progress()
    if "--stats" in sys.argv:
        return print("\n".join(progress_lines(book, prog)))
    pause = Pause()
    pause.start()
    os.environ.setdefault("ESCDELAY", "25")

    def run(scr):
        ui = UI(scr, pause.on or pause.fake)
        if "today" in sys.argv or "type" in sys.argv:
            try:
                (session if "today" in sys.argv else type_test)(ui, book, prog)
            except Back:
                prog.save()
        else:
            menu(ui, book, prog)

    try:
        curses.wrapper(run)
    except KeyboardInterrupt:
        pass
    finally:
        prog.save()
        pause.stop()


if __name__ == "__main__":
    main()
