"""Spelling-based shorthand theory: every word -> one code, by fixed rules.

A code is made of letters of the word itself, in the order they are written
(generate = gnrt, never jnrt): no letter stands for a sound.

Layers, in order:
  0. Your most-typed words (my-words.json), most typed first: each takes the
     shortest code spelled from it that no word typed more has, two letters
     first, then three (--usage writes usage-codes.json; build_gregg.py puts
     them in dictionary.json). They come before the hand-picked briefs.
  1. Brief forms: hand-picked codes for common words (from build_gregg.py).
  2. Core rule: prefix letter + first N consonant letters of the stem
     (+ the stem's leading vowel) + suffix letters. Vowels are dropped, the
     same consonant twice in a row counts once (library = lbr), y only counts
     at the start of a word. The whole code is at
     most MAX_CODE letters: when the prefix, vowel and endings take room,
     the stem keeps fewer letters (never fewer than MIN_STEM).
  3. Shortest first: every word, most common first, takes a three-letter
     code where a natural one is free (first consonants, first + last). Only
     then the four-letter rule code; on a clash there, one more consonant,
     then its first vowel (where the word has it), then fewer consonants.
  4. Your words (my-words.json, written by harvest.py): words you use often
     that still have no code get one from their spelling, out of the codes
     nothing above uses. Four-letter words get two letters (page = pe).

Run:  theory.py --usage        rebuild usage-codes.json (your words' codes)
      theory.py --espanso      rebuild rule-codes.json (build_gregg.py runs both)
      theory.py <cmudict> <briefs.py> <out.json> [N-words] [hunspell .dic]

Names (and other always-capitalised words: places, days, languages) get no
code: a word counts as one if the dictionary only has it with a capital.
"""
import json
import os
import re
import subprocess
import sys

from itertools import combinations

from wordfreq import top_n_list, zipf_frequency

STEM_CONSONANTS = 4
STEM_MODE = "headtail"  # first N-1 consonant letters + the last one
MAX_CODE = 4            # plain codes are at most this long (including -> indg)
MIN_STEM = 2            # ...but the stem always keeps its first and last sound
MIN_WORD = 5            # shorter words are typed in full
# Tier 1 = the 10,000 most common words + extra-words.json; tier 2 = the next
# ones up to TOTAL_WORDS. Tier 2 only gets codes tier 1 left free, so growing
# the vocabulary never changes a code you already know.
TOTAL_WORDS = int(__import__('os').environ.get('THEORY_WORDS', '30000'))
TOKEN_ZIPF = 3.0

# Suffixes: (code, spelling ending, how to rebuild the stem's spelling).
# A suffix only counts if the rebuilt stem is itself a known word.
SUFFIXES = [
    ("s",  "ies",  lambda w: [w[:-3] + "y"]),
    ("s",  "es",   lambda w: [w[:-2], w[:-1]]),
    ("s",  "s",    lambda w: [w[:-1]] if not w.endswith("ss") else []),
    ("d",  "ied",  lambda w: [w[:-3] + "y"]),
    ("d",  "ed",   lambda w: [w[:-2], w[:-1], w[:-3]]),
    ("g",  "ing",  lambda w: [w[:-3], w[:-3] + "e", w[:-4]]),
    ("l",  "ily",  lambda w: [w[:-3] + "y"]),
    ("l",  "ly",   lambda w: [w[:-2], w[:-1] + "e"]),
    ("r",  "ier",  lambda w: [w[:-3] + "y"]),
    ("r",  "er",   lambda w: [w[:-2], w[:-1], w[:-3]]),
    ("m",  "ment", lambda w: [w[:-4]]),
    ("ns", "iness", lambda w: [w[:-5] + "y"]),
    ("ns", "ness", lambda w: [w[:-4]]),
    ("f",  "iful", lambda w: [w[:-4] + "y"]),
    ("f",  "ful",  lambda w: [w[:-3]]),
    ("b",  "able", lambda w: [w[:-4], w[:-4] + "e", w[:-5]]),
    ("b",  "ible", lambda w: [w[:-4], w[:-4] + "e"]),
    ("t",  "ity",  lambda w: [w[:-3], w[:-3] + "e"]),
    ("z",  "ize",  lambda w: [w[:-3], w[:-3] + "e"]),
]
# -tion / -sion: n, by spelling; the stem need not be a word.
SHUN = ("tion", "sion")

# Prefixes: (code, spelling start). The rest must be a known word,
# except com-/con- and ex-, which only need enough letters after them.
PREFIXES = [("r", "re"), ("u", "un"), ("ds", "dis")]   # plus com-/con- -> c, ex- -> x

# Things people type as-is: never use these as codes.
TECH = set("""src cfg pkg ctx msg img env str len ptr tmp dir doc lib bin usr
var val arr num idx cnt buf req res err fmt dbg prod dev sdk http html css sql npm
ssh tls dns tcp udp cpu gpu ssd hdd usb mkv jpg png gif svg pdf txt csv xml yml
thx pls plz btw fyi idk tbh brb smh nvm tmrw def fn ok kb mb gb rpm dpi fps px
cmd ctl dlg wnd pwd sudo mkdir chmod chown grep sed awk curl wget""".split())


def load_cmudict(path):
    pron = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split("#")[0].strip()
            if not line:
                continue
            word, *ph = line.split()
            if "(" in word:
                continue                      # keep the first pronunciation
            pron[word] = [re.sub(r"\d", "", p) for p in ph]
    return pron


def load_config(path):
    """briefs.json: your hand-picked codes (briefs and short codes) and fixes."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_briefs(path):
    cfg = load_config(path)
    return {**cfg["briefs"], **cfg.get("phrases", {}), **cfg["short"]}


class Theory:
    def __init__(self, pron, briefs):
        self.pron = pron
        self.brief_of = {w: c for c, w in briefs.items()}

    def known(self, w):
        return len(w) >= 3 and w in self.pron and zipf_frequency(w, "en") >= 2.0

    def split_suffixes(self, word, max_n=2):
        """Peel up to two suffixes off the end. Returns (stem, [codes], the stem's letters
        that go into the code), or letters None for a word that is not in the dictionary."""
        codes, stem, cut = [], word, 0
        for _ in range(max_n):
            if stem in self.brief_of:
                break
            for code, end, rebuild in SUFFIXES:
                if stem.endswith(end) and len(stem) > len(end):
                    hit = next((s for s in rebuild(stem) if self.known(s)), None)
                    if hit:
                        codes.insert(0, code)
                        stem = hit
                        cut += len(end)
                        break
            else:
                break
        if stem not in self.pron:
            return stem, codes, None
        # The code is spelled from the word as written, so its letters come from
        # the word with the endings cut off (simply = simp + ly), not from the
        # dictionary form of the stem (simple).
        letters = word[:len(word) - cut] if cut else stem
        # -tion / -sion, also under another ending:
        # congratulations = congratulation + s = (congratula + n) + s.
        if stem not in self.brief_of and len(codes) < 2:
            for tail in SHUN:
                if letters.endswith(tail) and len(letters) - len(tail) >= 2:
                    return stem, ["n"] + codes, letters[:-len(tail)]
        return stem, codes, letters

    def split_prefix(self, stem, letters):
        """letters: the part of the stem that goes into the code (the stem, or the stem
        without -tion). Returns (prefix code, the rest's spelling, the rest's letters)."""
        for code, start in PREFIXES:
            rest = stem[len(start):]
            if stem.startswith(start) and self.known(rest) and len(letters) > len(start):
                return code, rest, letters[len(start):]
        for code, starts in (("x", ("ex",)), ("c", ("com", "con"))):
            n = len(starts[0])
            # Enough must follow the prefix to tell words apart (context, not comic).
            if stem[:n] in starts and len(self.skeleton(letters[n:])[1]) >= 2:
                return code, stem[n:], letters[n:]
        return "", stem, letters

    @staticmethod
    def skeleton(letters):
        """Leading vowel (if it starts with one) + the consonant letters as written.
        The same letter twice in a row counts once, with or without a vowel between
        (letter = ltr, library = lbr); y only counts at the start (year)."""
        lead = letters[0] if letters[:1] in ("a", "e", "i", "o", "u") else ""
        out = []
        for i, c in enumerate(letters):
            if c in "aeiou" or (c == "y" and i) or (out and out[-1] == c):
                continue
            out.append(c)
        return lead, out

    def encode(self, word, n=None):
        """Returns dict with the code and how it was built.
        n: how many stem letters to keep. Left out, the rule decides: up to
        STEM_CONSONANTS, fewer if the code would pass MAX_CODE letters."""
        if word in self.brief_of:
            return {"code": self.brief_of[word], "rule": "brief"}
        stem, sfx, letters = self.split_suffixes(word)
        if not letters:
            return None
        if stem in self.brief_of and sfx:
            return {"code": self.brief_of[stem] + "".join(sfx), "rule": "brief+suffix",
                    "stem": stem, "suffix": sfx}
        pre, core, letters = self.split_prefix(stem, letters)
        # A gh you do not say (light, thought, through) is left out, and such a
        # word keeps its vowel: light = lit, night = nit, right = rit.
        quiet = letters
        if not re.match(r"laugh|draught", core):       # there gh is said, as f
            quiet = re.sub(r"(?<=[aeiou])gh(?=t)|(?<=i)gh$", "", letters)
            if re.fullmatch(r"(al)?though|through|thorough|borough|dough|plough", letters):
                quiet = letters[:-2]
        gh = quiet != letters
        letters = quiet
        lead, cons = self.skeleton(letters)
        if pre:
            lead = ""
        if len(cons) < 1:
            return None
        if n is None:
            room = MAX_CODE - len(pre) - len(lead) - len("".join(sfx))
            n = max(MIN_STEM, min(STEM_CONSONANTS, room))
        pick = cons[:n] if STEM_MODE == "first" or len(cons) <= n else cons[:n - 1] + cons[-1:]
        # The same code with the word's first vowel after its first letter, where
        # the word has it (script: scrt -> scrit), for when the plain code is taken.
        vi = next((i for i in range(1, len(letters)) if letters[i] in "aeiou"), None)
        voweled = None
        if vi is not None:
            k = min(len(self.skeleton(letters[:vi])[1]), len(pick))
            voweled = pre + lead + "".join(pick[:k]) + letters[vi] + "".join(pick[k:]) + "".join(sfx)
        return {"code": pre + lead + "".join(pick) + "".join(sfx), "rule": "core", "voweled": voweled, "gh": gh,
                "prefix": pre, "stem": core, "lead": lead, "cons": "".join(cons), "sounds": cons,
                "suffix": sfx, "n": n}


def load_names(dic_path):
    lower, cap = set(), set()
    if not dic_path:
        return set()
    with open(dic_path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            w = line.split("/")[0].strip()
            if w.isalpha():
                (cap if w[0].isupper() else lower).add(w.lower())
    names = set()
    for w in cap - lower:
        # "states", "numbers": a plural or other form of an ordinary word.
        stems = [st for _, end, rebuild in SUFFIXES if w.endswith(end) for st in rebuild(w)]
        if not any(st in lower for st in stems):
            names.add(w)
    return names


def _json(name, key):
    """A list or map from one of the JSON files next to this script; empty when it is missing."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f).get(key) or {}


def with_extra_words(words):
    """Add words from extra-words.json, coded by the same rules.
    They slot in by how common they are, so clashes resolve the usual way."""
    extra_words = _json("extra-words.json", "words")
    if not extra_words:
        return words
    have = set(words)
    extra = []
    for w in extra_words:
        w = w.strip().lower()
        if re.fullmatch(r"[a-z]+", w) and w not in have:
            extra.append(w)
            have.add(w)
    rank = {w: i for i, w in enumerate(words)}
    merged = sorted(words + extra, key=lambda w: (-zipf_frequency(w, "en"), rank.get(w, 10**9), w))
    return merged


def shell_commands():
    """Commands, plus your zsh aliases, functions and builtins (`z dir`, `l`)."""
    out = subprocess.run(["bash", "-c", "compgen -c"], capture_output=True, text=True).stdout
    zsh = subprocess.run(["zsh", "-ic", "print -l ${(k)aliases} ${(k)functions} ${(k)builtins}"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    return {c.strip().lower() for c in (out + zsh).split()}


def load_blocked():
    """Your own never-a-code words (Finglish etc.), from blocked.json."""
    return {w.lower() for w in _json("blocked.json", "words")}


BLOCKED = load_blocked()


def load_typed():
    """Tokens you type as-is (xdg, vars, impl): typed-tokens.json, written by harvest.py."""
    return set(_json("typed-tokens.json", "tokens"))


TYPED = load_typed()


def load_my_words():
    """(word, times typed), most used first: my-words.json, written by harvest.py."""
    words = _json("my-words.json", "words")
    return sorted(((w, int(n)) for w, n in words.items()), key=lambda x: -x[1])


def spelled_from(code, word):
    """True if the code is letters of the word, in the word's order."""
    rest = iter(word)
    return all(c in rest for c in code)


def readable(code, word):
    """False for a code that is nearly all vowels (inconsistency ioy, build bui):
    after its first letter a code of three letters or more has at most one vowel
    or y, unless the word has too few consonants for that (audio)."""
    later = re.sub(r"[aeiouy]", "", re.sub(r"(.)\1", r"\1", word[1:]))
    vowels = sum(c in "aeiouy" for c in code[1:])
    return len(code) < 3 or vowels <= max(1, len(code) - 1 - len(later))


def spelled(word, count):
    """Code candidates from the spelling alone (no pronunciation needed), best first.
    Two letters only for four-letter words and for words you type a lot."""
    w = re.sub(r"(.)\1", r"\1", word)
    cons = [c for c in w[1:] if c not in "aeiouy"]
    vows = [c for c in w[1:] if c in "aeiou"]
    out = []
    if len(word) == 4 or count >= 100:
        out += [w[0] + c for c in cons + vows]
    for n in (2, 3):
        if len(cons) > n:
            out.append(w[0] + "".join(cons[:n - 1]) + cons[-1])   # first sounds + the last, as the rule does
        out.append(w[0] + "".join(cons[:n]))
    if w[0] not in "aeiou":
        out += [w[0] + v + "".join(cons[:k]) for v in vows[:1] for k in (2, 3)]
    out += [word[:3], word[:4]]
    # Then any three or four letters of the word in order, earliest letters first
    # (status: sta, stt, stu, sts ...), so a word you use a lot is not left out
    # just because its first choices are taken.
    from itertools import combinations
    for n in (3, 4):
        out += [w[0] + "".join(w[i] for i in idx) for idx in combinations(range(1, len(w)), n - 1)]
    return [c for c in dict.fromkeys(out) if 2 <= len(c) <= len(word) - 2 and spelled_from(c, word) and readable(c, word)]


def personal_blocked(code, cmds):
    """As blocked_reason, but for two letters it trusts your own typing (typed-tokens.json)
    over general word counts, which call nearly every letter pair a common token."""
    if code in BLOCKED or code in TYPED or code in TECH or code in cmds:
        return True
    return zipf_frequency(code, "en") >= (4.5 if len(code) == 2 else TOKEN_ZIPF)


def blocked_reason(code, cmds):
    if code in BLOCKED:
        return "your word (blocked.json)"
    if code in TYPED:
        return "you type it as-is (typed-tokens.json)"
    if code in TECH:
        return "tech abbreviation"
    if code in cmds:
        return "shell command"
    if zipf_frequency(code, "en") >= TOKEN_ZIPF:
        return "typed as-is (common token)"
    return None


DICTIONARY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dictionary.json")


def load_dictionary(kinds=None):
    """code -> word in dictionary.json (of the given kinds, or all); empty when there is none yet.
    A code that is nearly all vowels is left out, so its word gets a new one."""
    path = os.environ.get("THEORY_PREVIOUS") or DICTIONARY
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        codes = json.load(f)["codes"]
    return {c: e["word"] for c, e in codes.items() if (kinds is None or e["kind"] in kinds)
            and (not e["word"].isalpha() or readable(c, e["word"]))}


def load_previous():
    """word -> code of the rule-made codes you have now (before this rebuild)."""
    return {w: c for c, w in load_dictionary({"rule"}).items()}


def load_existing(path):
    """The hand codes (your words, briefs and their endings) from hand-codes.json: never reused."""
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return dict(json.load(f)["codes"])


def load_hand_fixes(path):
    """The fixes and apostrophe forms from hand-codes.json: triggers too, so never codes."""
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return {**d.get("fixes", {}), **d.get("tails", {})}


def main(cmu_path, briefs_path, out_path, n_words=10000, dic_path=None, existing_yml=None):
    pron = load_cmudict(cmu_path)
    briefs = load_briefs(briefs_path)
    existing = load_existing(existing_yml)
    if existing:                                       # a brief that gave way to one of your words
        briefs = {c: w for c, w in briefs.items() if existing.get(c) == w}
    th = Theory(pron, briefs)
    # Your most-typed words are briefs too, so their endings follow them
    # (create = cr, so creates = crs).
    th.brief_of.update({w: c for w, c in load_usage().items() if existing.get(c) == w})
    cmds = shell_commands()
    taken = {c: w for c, w in briefs.items()}          # layer 1 owns its codes
    taken.update(existing)
    existing_code = {w: c for c, w in existing.items()}
    taken.update(load_hand_fixes(existing_yml))        # fixes (teh, dont) are triggers too
    names = load_names(dic_path)
    previous = load_previous()
    rows, stats = [], {"no_pronunciation": 0, "too_short": 0, "dropped": 0, "names": 0}
    every = [w for w in top_n_list("en", max(n_words, TOTAL_WORDS) * 2) if re.fullmatch(r"[a-z]+", w)]
    in_top = set(every[:n_words])
    tier1 = with_extra_words(every[:n_words])
    in1 = set(tier1)
    words = tier1 + [w for w in every[:TOTAL_WORDS] if w not in in1]
    tier_of = {w: 1 if w in in1 else 2 for w in words}

    pending = []
    for rank, w in enumerate(words, 1):
        if w in existing_code:                         # already a brief or brief + ending
            rows.append({"w": w, "r": rank, "c": existing_code[w], "how": "brief"})
            continue
        if w in names and w not in th.brief_of:
            stats["names"] += 1
            continue
        if len(w) < MIN_WORD and w not in th.brief_of:
            stats["too_short"] += 1
            continue
        if w not in pron and w not in th.brief_of:
            stats["no_pronunciation"] += 1
            continue
        e = th.encode(w)
        if not e:
            stats["no_pronunciation"] += 1
            continue
        if e["rule"] == "brief":
            rows.append({"w": w, "r": rank, "c": e["code"], "how": "brief"})
            continue
        # Candidates in order: plain code, one more consonant, vowel inserted.
        cands = [(e["code"], e["rule"])]
        if e["rule"] == "core" and e["gh"] and e["voweled"]:
            cands.insert(0, (e["voweled"], "silent gh"))
        if e["rule"] == "core":
            for k in range(e["n"] + 1, len(e["sounds"]) + 1):
                cands.append((th.encode(w, k)["code"], "more consonants"))
            if e["voweled"]:
                cands.append((e["voweled"], "vowel added"))
            # Short words whose consonants alone are too long to save anything
            # (match = mtch) drop the middle ones: mth.
            for k in range(e["n"] - 1, MIN_STEM - 1, -1):
                cands.append((th.encode(w, k)["code"], "fewer letters"))
        # Last resort: the code this word had before, so a new brief that takes
        # its code (work = wk takes walked's wkd) does not leave it with none.
        # (Only a code spelled from the word: the old sound codes are not kept.)
        if previous.get(w) and spelled_from(previous[w], w) and previous[w] not in (c for c, _ in cands):
            cands.append((previous[w], "kept"))
        # Complete = the code keeps every consonant letter (nothing cut off).
        complete = e["rule"] != "core" or len(e["sounds"]) <= e["n"]
        pending.append((rank, w, e, cands, complete, tier_of[w]))

    def usable(w, code, how=None):
        if len(w) - len(code) < 2:
            return "saves <2"
        if not spelled_from(code, w):
            return "not spelled from the word"
        if not readable(code, w):
            return "nearly all vowels"
        if code in taken:
            return f"taken by {taken[code]}"
        if how == "silent gh":
            # nit and mit are words, but rare next to night and might, and not ones
            # you type. A code that is a word in real use stays blocked (fit, sit,
            # wit, knit), unless its gh-word is far more common than it.
            if code in BLOCKED or code in TYPED or code in TECH or code in cmds:
                return "you type it as-is"
            common = zipf_frequency(code, "en")
            if common >= TOKEN_ZIPF and zipf_frequency(w, "en") - common < 0.8:
                return "a word in its own right"
            return None
        return blocked_reason(code, cmds)

    my_count = dict(load_my_words())

    def assign(rank, w, e, code, how, why_not):
        taken[code] = w
        if how == "kept" and code in spelled(w, my_count.get(w, 0)):
            how = "yours"                              # its spelling code from an earlier build
        row = {"w": w, "r": rank, "c": code, "how": how,
               "parts": {k: e.get(k) for k in ("prefix", "lead", "cons", "sounds", "suffix", "stem")}}
        row["parts"]["n"] = e.get("n")
        if how == "more consonants":
            row["parts"]["n"] = next(k for k in range(e["n"] + 1, len(e["sounds"]) + 1)
                                     if th.encode(w, k)["code"] == code)
        if how != e["rule"]:
            row["first"] = why_not
        rows.append(row)

    # Every word, most common first, takes the shortest code it can: three
    # letters where a natural one is free, else the rule's four. At the same
    # length a word keeps the code it already has, so a rebuild moves little.
    # (Two letters are kept for the words you type most: usage_codes.)
    left = []
    for tier in (1, 2):
        for rank, w, e, cands, complete, t in pending:
            if t != tier:
                continue
            old = previous.get(w)
            order, short = [], []
            if e["rule"] == "brief+suffix":            # follows its word's code (cr create: crs)
                order.append(cands[0])
            elif len(w) >= 5:
                short = [(c, how) for c, how in cands if len(c) == 3 and how == "silent gh"]
                # A five-letter word has no longer code to fall back on, so it may use
                # any three of its letters in order.
                short += [(c, "fewer letters") for c in usage_candidates(th, w, 3, th.brief_of, every=len(w) == 5)]
                if old and len(old) <= 3:
                    order.append((old, "kept"))
                order += short
            # Then four letters: the code it has, the rule's code, or the first
            # letter + any three later consonants (productivity: pdvt).
            if old and len(old) == 4:
                order.append((old, "kept"))
            order += [(c, how) for c, how in cands if len(c) <= 4]
            if e["rule"] == "core" and len(w) >= 6:
                lead, sk = th.skeleton(re.sub(r"(.)\1", r"\1", w))
                base = ([lead] if lead else []) + sk
                short += [(base[0] + "".join(x), "fewer letters") for x in combinations(base[1:], 3)]
                order += short[-len(list(combinations(base[1:], 3))):] if len(base) > 3 else []
            if old:
                order.append((old, "kept"))
            order += cands
            why_not, seen = [], set()
            for code, how in order:
                if (code, how == "silent gh") in seen:  # silent gh is checked by its own, looser test
                    continue
                seen.add((code, how == "silent gh"))
                r = usable(w, code, how)
                if not r:
                    if how in ("kept", "fewer letters"):   # name it by the rule that gives it, if one does
                        how = next((h for c, h in cands + short if c == code and h != "kept"), how)
                    assign(rank, w, e, code, how, why_not)
                    break
                why_not.append(f"{code}: {r}")
            else:
                left.append((rank, w, e, why_not))
    # Words still without a code, once everyone has had a turn: any three or
    # four of the word's letters in order (party: pry), rather than none.
    for rank, w, e, why_not in left:
        code = next((c for c in spelled(w, 0) if len(c) >= 3 and not usable(w, c)), None)
        if code:
            assign(rank, w, e, code, "fewer letters", why_not)
        else:
            stats["too_short" if all("saves" in x for x in why_not) else "dropped"] += 1
            rows.append({"w": w, "r": rank, "c": None, "why": why_not})
    # Layer 4: your own words that still have no code, from the codes left free.
    by_word = {r["w"]: r for r in rows}
    last_rank = len(words)
    mine = load_my_words()
    mine += [(w, 0) for w in tier1 if w not in in_top and w not in dict(mine)]   # extra-words.json
    for w, count in mine:
        if w in taken or w in existing_code or w in TECH or w in ("https", "www") or (by_word.get(w) or {}).get("c"):
            continue                                   # is a code itself, or already has one
        code = next((c for c in spelled(w, count) if c not in taken and not personal_blocked(c, cmds)), None)
        if not code:
            continue
        taken[code] = w
        if w in by_word:
            by_word[w].pop("why", None)
            by_word[w].update(c=code, how="yours")
        else:
            last_rank += 1
            rows.append({"w": w, "r": last_rank, "c": code, "how": "yours"})
    rows.sort(key=lambda r: r["r"])

    if out_path.endswith("rule-codes.json"):
        write_rules(rows, existing, out_path)
    else:
        json.dump({"rows": rows, "stats": stats, "n_words": len(words),
                   "stem_consonants": STEM_CONSONANTS, "max_code": MAX_CODE}, open(out_path, "w"))
    coded = [r for r in rows if r.get("c")]
    saved = sum(len(r["w"]) - len(r["c"]) for r in coded)
    letters = sum(len(r["w"]) for r in coded)
    by = {}
    for r in coded:
        by[r["how"]] = by.get(r["how"], 0) + 1
    print(f"words: {len(words)}  coded: {len(coded)}  by rule: {by}")
    print(f"not coded: {stats}")
    print(f"letters saved on coded words: {saved}/{letters} = {saved / letters:.0%}")


USAGE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage-codes.json")


def load_usage():
    """word -> code for your most-typed words (usage-codes.json, written by --usage)."""
    if not os.path.exists(USAGE_PATH):
        return {}
    return json.load(open(USAGE_PATH))


def load_real_words(dic_path):
    """Lower-case dictionary words: a code that is one of these is a word, not an abbreviation."""
    out = set()
    with open(dic_path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            w = line.split("/")[0].strip()
            if w.isalpha() and w.islower():
                out.add(w)
    return out


def usage_blocked(code, cmds, real):
    """Never a code: what you type as-is, commands, and common words or tokens."""
    if code in BLOCKED or code in TYPED or code in TECH or code in cmds:
        return True
    common = zipf_frequency(code, "en")
    if len(code) == 2:
        return common >= 4.5
    return common >= (TOKEN_ZIPF if code in real else 4.0)


def usage_candidates(th, word, length, assigned, every=True):
    """Codes of this length for a word, most natural first.
    every: then also any letters of the word in order, so a word you type is not left out."""
    out = []
    # An ending follows its stem: create = ct, so created = ctd.
    stem, sfx, _ = th.split_suffixes(word)
    if sfx and stem in assigned:
        out.append(assigned[stem] + "".join(sfx))
    w = re.sub(r"(.)\1", r"\1", word)
    cons = [c for c in w[1:] if c not in "aeiouy"]
    vows = [c for c in w[1:] if c in "aeiou"]
    if length == 2:
        # Short words: first + last consonant (like = lk, from = fm); longer
        # ones: the consonants in order (website = wb).
        order = cons[-1:] + cons if len(word) <= 5 else cons
        out += [w[0] + c for c in order + vows]
    else:
        if word in th.pron:
            for n in range(2, length + 1):
                e = th.encode(word, n)
                if e and e["rule"] == "core":
                    out.append(e["code"])
        if length == 3:
            lead, sk = th.skeleton(w)
            base = ([lead] if lead else []) + sk
            out.append("".join(base[:3]))
            out.append("".join(base[:2] + base[-1:]))
            out += ["".join(base[:2] + [c]) for c in base[2:]]
            out += ["".join(base[:1] + [c] + base[-1:]) for c in base[2:]]
            out.append(word[:3])
            # Then the first letter + any two later consonants (school: scl, sch, shl),
            # then first letter + first vowel + a consonant (sco, sol).
            out += [base[0] + a + b for a, b in combinations(base[1:], 2)]
            vi = next((i for i in range(1, len(w)) if w[i] in "aeiou"), None)
            if vi:
                out += [w[0] + w[vi] + c for c in w[vi + 1:] if c not in "aeiouy"]
        if every:
            out += spelled(word, 0)
    return [c for c in dict.fromkeys(out) if len(c) == length and spelled_from(c, word) and readable(c, word)]


def usage_codes(th, cmds, hand, fixes, current, mine, real, pinned=()):
    """Your most-typed words get the shortest codes: each word in turn, most typed
    first, takes its most natural two-letter code that no word typed more has,
    else a three-letter one, and so on. A word keeps the code it has when
    nothing shorter is left. A word that is one of your words plus an ending
    takes that word's code plus the ending letter (image ia, images ias), and
    those codes are kept free for it.

    hand: the hand-picked briefs; current: code -> word as espanso has it now.
    Phrases, contractions, one-letter codes, pinned briefs and fixes are never touched."""
    fixed = {c for c, w in hand.items() if len(c) == 1 or " " in w or "'" in w or c in pinned} | set(fixes)
    fixed |= {c for c, w in current.items() if not re.fullmatch(r"[a-z]+", w)}
    fixed_words = {w for c, w in hand.items() if c in fixed}
    cur = {}
    for c, w in current.items():
        if c not in fixed and re.fullmatch(r"[a-z]+", w) and (w not in cur or len(c) < len(cur[w])):
            cur[w] = c
    # A four-letter word can only use a two-letter code (anything longer saves
    # too little), so it counts double: been keeps bn although button is typed more.
    count = {w: n * (2 if len(w) == 4 else 1) for w, n in mine}
    typed = dict(mine)
    skip = lambda w: w in fixed or w in fixed_words or w in BLOCKED or w in TECH or w in ("https", "www")

    def peel(word):
        """(stem, ending letter) for each way to read word as a stem plus one ending."""
        for code, end, rebuild in SUFFIXES:
            if word.endswith(end) and len(word) > len(end) + 1:
                for s in rebuild(word):
                    yield s, code

    def ending_of(w):
        """(stem, ending letters) when w is one of your words plus endings (images =
        image + s, settings = setting + s), else None."""
        for s, c in peel(w):
            if s in count and not skip(s):
                return s, c
        for s, c in peel(w):
            for s2, c2 in peel(s):
                if s2 in count and not skip(s2):
                    return s2, c2 + c
        return None

    def allocate(reserved):
        holder = {c: w for w, c in cur.items()}
        assigned, used, moves, wants = {}, set(), [], {}

        def take(w, code):
            old = cur.get(w) if holder.get(cur.get(w)) == w else None
            if old and old != code:
                del holder[old]
            holder[code] = w
            used.add(code)
            assigned[w] = code
            moves.append((w, typed.get(w, 0), cur.get(w), code))

        def shortest(w, n):
            have = cur.get(w) if holder.get(cur.get(w)) == w else None
            if have and reserved.get(have, w) != w:
                have = None
            best = have
            for length in range(2, len(w) - 1):        # a code saves at least 2 letters
                if have and len(have) <= length:
                    break
                pick = None
                for c in usage_candidates(th, w, length, assigned):
                    if c in fixed or c in used or reserved.get(c, w) != w or usage_blocked(c, cmds, real):
                        continue
                    h = holder.get(c)
                    # Free, or held by a word you type less (or not at all).
                    if h is None or h == w or count.get(h, 0) < n:
                        pick = c
                        break
                if pick:
                    best = pick
                    break
            return best

        later = []
        for w, n in sorted(count.items(), key=lambda x: -x[1]):
            if skip(w):
                continue
            if ending_of(w):
                later.append((w, n))
                continue
            best = shortest(w, n)
            if best:
                take(w, best)
        for w, n in later:
            stem, ends = ending_of(w)
            c = assigned[stem] + ends if stem in assigned else None
            ok = c and len(w) - len(c) >= 2 and c not in fixed and not (
                c in BLOCKED or c in TYPED or c in TECH or c in cmds)
            if ok:
                wants[c] = w
            if ok and c not in used:
                take(w, c)
            else:
                best = shortest(w, n)                   # the rule's code is taken: the usual way
                if best:
                    take(w, best)
        return assigned, used, moves, holder, wants

    reserved = {}
    for _ in range(4):                                 # settle: stems rarely move once endings are kept free
        assigned, used, moves, holder, wants = allocate(reserved)
        if wants == reserved:
            break
        reserved = wants
    # Hand-picked briefs of four or more letters, for words you type little:
    # three letters where a natural code is free.
    for c0, w in sorted(hand.items(), key=lambda x: -zipf_frequency(x[1], "en")):
        if c0 in fixed or w in assigned or w in count or len(c0) < 4 or len(w) < 5:
            continue
        have = cur.get(w) if holder.get(cur.get(w)) == w else None
        if not (have and len(have) <= 3):
            have = next((c for c in usage_candidates(th, w, 3, assigned, every=False)
                         if c not in fixed and c not in used and not usage_blocked(c, cmds, real)
                         and holder.get(c, w) not in count), None)
        if have:
            holder.pop(cur.get(w), None)
            holder[have] = w
            used.add(have)
            assigned[w] = have
            moves.append((w, 0, cur.get(w), have))
    return assigned, moves


def write_usage(cmu_path, briefs_path, dic_path):
    cfg = load_config(briefs_path)
    current = load_dictionary()                        # the codes you have now: kept where they still fit
    th = Theory(load_cmudict(cmu_path), {})
    assigned, moves = usage_codes(th, shell_commands(), {**cfg["briefs"], **cfg.get("phrases", {}), **cfg["short"]}, cfg["fixes"], current,
                                  load_my_words(), load_real_words(dic_path), set(cfg.get("pinned", [])))
    out = os.environ.get("USAGE_OUT") or USAGE_PATH
    json.dump(assigned, open(out, "w"), indent=0)
    changed = [m for m in moves if m[2] != m[3]]
    by = {}
    for _, _, _, c in moves:
        by[len(c)] = by.get(len(c), 0) + 1
    print(f"your words: {len(moves)} coded, by code length {dict(sorted(by.items()))}; {len(changed)} changed")
    if os.environ.get("USAGE_MOVES"):
        json.dump(moves, open(os.environ["USAGE_MOVES"], "w"))


def espanso_matches(pairs):
    """Two matches per code: mk -> make, and Mk / MK -> Make.

    Not propagate_case: that turns MK into MAKE, and MK is what you get when
    Shift is still down on the second letter of a code at the start of a sentence.
    """
    out = []
    for code, word in pairs:
        out.append({"trigger": code, "replace": word, "word": True})
        out.append({"triggers": sorted({code.capitalize(), code.upper()}),
                    "replace": word[0].upper() + word[1:], "word": True})
    return out


def write_rules(rows, existing, out_path):
    """The rule-made codes as JSON (code -> word and how the rules got it), for build_gregg.py
    to merge into dictionary.json."""
    new = {r["c"]: {"word": r["w"], "how": r["how"]} for r in rows if r.get("c") and r["c"] not in existing}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(new, f, ensure_ascii=False)
    print(f"wrote {len(new)} rule codes to {out_path}")


# Prefixes a code follows: re-, un-, dis- + a word with a code take that code
# behind r, u or ds (generate gn, regenerate rgn). com-/con-/ex- are left out:
# context, compress and configure are not text, press and figure with a prefix.
FAMILY_PREFIXES = [("re", "r"), ("un", "u"), ("dis", "ds"),
                   ("in", "i"), ("im", "i"), ("il", "i"), ("ir", "i")]
# Nouns and adjectives made from another word: consistency = consistent + c,
# generation = generate + n, availability = available + t, historical = historic + l.
RELATED = [
    ("c", "ency", lambda w: [w[:-4] + "ent"]),
    ("c", "ancy", lambda w: [w[:-4] + "ant"]),
    ("c", "ence", lambda w: [w[:-4] + "ent", w[:-4], w[:-4] + "e"]),
    ("c", "ance", lambda w: [w[:-4] + "ant", w[:-4], w[:-4] + "e"]),
    ("n", "ation", lambda w: [w[:-5] + "ate", w[:-5] + "e", w[:-5]]),
    ("n", "ition", lambda w: [w[:-5] + "e"]),
    ("n", "tion", lambda w: [w[:-4] + "t", w[:-4] + "te"]),
    ("n", "sion", lambda w: [w[:-4] + "d", w[:-4] + "de", w[:-4] + "se", w[:-4] + "s"]),
    ("t", "ability", lambda w: [w[:-5] + "le"]),
    ("t", "ibility", lambda w: [w[:-5] + "le"]),
    ("l", "ical", lambda w: [w[:-2]]),
]
FAMILY_EXTRA_ZIPF = 2.5
INCONSISTENT = 3.0          # a word you type left out of its family costs as much as 3 more keys a use     # a derived word not in the dictionary yet joins at this frequency
FINAL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "final-codes.json")


def weight_of(w, typed):
    """How much a word counts: times typed, double for four-letter words (as usage_codes)."""
    return typed.get(w, 0) * (2 if len(w) == 4 else 1)


def load_dictionary_kinds():
    """word -> kind in dictionary.json now."""
    path = os.environ.get("THEORY_PREVIOUS") or DICTIONARY
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {e["word"]: e["kind"] for e in json.load(f)["codes"].values()}


def family_parent(w, have, zipf=None, skip=()):
    """(base, prefix code, ending code) when w is a word in `have` plus one ending
    (generates = generate + s) or one prefix (regenerate = r + generate); else None.
    An ending is tried first, so regenerated = regenerate + d. The base has at
    least four letters; of several bases (figured: figure, figur) the most common.
    skip: words that only look derived (briefs.json not_derived)."""
    if w in skip:
        return None
    zipf = zipf or (lambda x: zipf_frequency(x, "en"))
    best = None
    for code, end, rebuild in SUFFIXES:
        if not (w.endswith(end) and len(w) > len(end) + 1):
            continue
        cut = w[:-len(end)]
        for s in rebuild(w):
            if s == w or s not in have or len(s) < 4:
                continue
            # A letter more off than the ending only for a doubled one (planned:
            # plan, but planted is not plan), and -es only after s x z ch sh o.
            if len(s) < len(cut) and not (len(s) == len(cut) - 1 and cut[-1] == cut[-2]):
                continue
            if end == "es" and s == cut and not s.endswith(("s", "x", "z", "ch", "sh", "o")):
                continue
            if best is None or zipf(s) > zipf(best[0]):
                best = (s, "", code)
    if best:
        return best
    for code, end, rebuild in RELATED:
        if w.endswith(end):
            for s in rebuild(w):
                if s != w and s in have and len(s) >= 4:
                    return s, "", code
    for start, code in FAMILY_PREFIXES:
        rest = w[len(start):]
        if w.startswith(start) and rest in have and len(rest) >= 4:
            return rest, code, ""
    return None


def families(hand_path, rule_path, briefs_path, dic_path, cmu_path, out_path=FINAL_PATH):
    """Make every code follow its family: a word that is another word plus an
    ending or a prefix gets that word's code plus the ending's or prefix's
    letters, so gn generate gives gns generates, gnd generated, rgn regenerate,
    rgnd regenerated, and gns can no longer be grounds.

    Families go in order of how much you type them (then how common they are);
    each root keeps its code where its whole family fits around it, else takes
    the first code that fits. A derived code that a family before it holds, or
    that is blocked, leaves that word without a code: never with a code that
    does not follow its family. Phrases, contractions, fixes, one-letter codes
    and the short briefs never move."""
    hand = json.load(open(hand_path, encoding="utf-8"))
    rules = json.load(open(rule_path, encoding="utf-8"))
    cfg = load_config(briefs_path)
    cmds, real = shell_commands(), load_real_words(dic_path)
    th = Theory(load_cmudict(cmu_path), {})
    typed = dict(load_my_words())
    skip = set(cfg.get("not_derived", []))

    current, kind = {}, {}                              # code -> word, code -> kind
    for c, e in rules.items():
        current[c], kind[c] = e["word"], "rule"
    for c, w in hand["codes"].items():
        current[c], kind[c] = w, hand["kinds"][c]
    triggers = set(hand.get("fixes", {})) | set(hand.get("tails", {}))
    short = {c: w for c, w in cfg["short"].items() if current.get(c) == w}
    pinned = {c for c in cfg.get("pinned", []) if current.get(c) == cfg["briefs"].get(c)}
    fixed = {c: w for c, w in current.items()
             if len(c) == 1 or not re.fullmatch(r"[a-z]+", w) or c in short or c in pinned}
    layer_code = {}
    for c, w in current.items():
        if c not in fixed and (w not in layer_code or len(c) < len(layer_code[w])):
            layer_code[w] = c
    fixed_word = {w: c for c, w in fixed.items() if re.fullmatch(r"[a-z]+", w)}
    # The code each word has in dictionary.json now comes first, so a rebuild
    # moves nothing that need not move; the layers' code is the next choice (a
    # word new to the layers, or one you now type enough for a shorter code).
    code_of = dict(layer_code)
    for c, w in load_dictionary().items():
        if c in fixed or w in fixed_word or not re.fullmatch(r"[a-z]+", w) or c in triggers:
            continue
        lc = layer_code.get(w)
        if lc is None or len(c) <= len(lc) or weight_of(w, typed) == 0:
            code_of[w] = c
    current = {**{c: w for w, c in code_of.items()}, **fixed}
    word_kind0 = {w: kind[c] for c, w in list(fixed.items())}
    for w, lc in layer_code.items():
        word_kind0[w] = kind[lc]
    prev_kind = load_dictionary_kinds()
    word_kind = {w: word_kind0.get(w) or prev_kind.get(w) for w in code_of}
    word_kind.update({w: kind[c] for w, c in fixed_word.items()})
    word_kind = {w: k for w, k in word_kind.items() if k}

    # Every word: the coded ones, plus words a coded word grows into (regenerated)
    have = set(code_of) | set(fixed_word)
    names = load_names(dic_path)
    pool = [w for w in top_n_list("en", 100000) if re.fullmatch(r"[a-z]{5,}", w)
            and w not in names and zipf_frequency(w, "en") >= FAMILY_EXTRA_ZIPF]
    zf = {}

    def zipf_of(x):
        if x not in zf:
            zf[x] = zipf_frequency(x, "en")
        return zf[x]

    # One-letter codes of three-letter words (t the, n and) are no base: thing is
    # not t + g. Longer words are (k like: ks likes, kd liked).
    bases = lambda: have - {w for w, c in fixed_word.items() if len(c) == 1 and len(w) <= 3}
    grew = True
    while grew:
        grew = False
        b = bases()
        for w in pool:
            if w not in have and family_parent(w, b, zipf_of, skip):
                have.add(w)
                b.add(w)
                grew = True

    parent, children = {}, {}
    b = bases()
    for w in have:
        if w in fixed_word:
            continue                                    # the short briefs are roots
        p = family_parent(w, b - {w}, zipf_of, skip)
        if p:
            parent[w] = p
            children.setdefault(p[0], []).append(w)
    zipf = {w: zipf_of(w) for w in have}

    def members(root):
        out, todo = [], sorted(children.get(root, []), key=lambda m: -zipf[m])
        while todo:
            m = todo.pop(0)
            out.append(m)
            todo += sorted(children.get(m, []), key=lambda x: -zipf[x])
        return out

    def weight(w):
        n = typed.get(w, 0)
        return n * (2 if len(w) == 4 else 1)

    roots = [w for w in have if w not in parent]
    fam = {r: members(r) for r in roots}
    prio = {r: (r in fixed_word, max(weight(m) for m in [r] + fam[r]), max(zipf[m] for m in [r] + fam[r]))
            for r in roots}

    taken = dict(fixed)
    taken.update({t: t for t in triggers})

    def free(code, w):
        if code in taken:
            return False
        o = owner.get(code)
        if o and o != w and family_root(o) != family_root(w) and not important(w):
            return False                                # a rare word takes no code you type (reread: not record's rrd)
        if code == code_of.get(w):
            return True                                 # it has this code now: it was checked then
        return not usage_blocked(code, cmds, real)

    def derive(root, code):
        out = {root: code}
        for m in fam[root]:
            base, pre, end = parent[m]
            out[m] = pre + out[base] + end
        return out

    def important(m):
        return weight(m) > 0 or (m in code_of and zipf[m] >= 3.5)

    # A code a word you type (or a hand-picked brief) has now: another family's
    # root does not take it, though a derived word may (lkg is liking's, as like is lk).
    owner = {c: w for c, w in current.items() if c not in fixed
             and (weight(w) > 0 or word_kind.get(w) == "brief")}

    def candidates(root):
        have_code = code_of.get(root)
        yours = prio[root][1] > 0
        out = [x for x in (have_code, layer_code.get(root)) if x]   # the code it has, where its family fits
        for n in (range(2, 6) if yours else range(3, 6)):
            out += usage_candidates(th, root, n, {}, every=False)
        out += [c for c in spelled(root, weight(root)) if len(c) >= (2 if yours else 3)]
        mine_ = {root, *fam[root]}
        return [c for c in dict.fromkeys(out) if len(root) - len(c) >= 2
                and (c == have_code or owner.get(c, root) in mine_)]

    def reads_as_other(code, w):
        """True if the code reads as another word's code plus an ending or a prefix,
        and that word with it is a word (lkg: like + g, liking); so bns is fine for
        buttons though bn is been: beens is no word."""
        for end in {c for c, _, _ in SUFFIXES}:
            base = code[:-len(end)]
            if code.endswith(end) and base in taken and family_root(taken[base]) != family_root(w):
                if any(parent[k][1:] == ("", end) for k in children.get(taken[base], [])):
                    return True
        for _, pre in FAMILY_PREFIXES:
            base = code[len(pre):]
            if code.startswith(pre) and base in taken and family_root(taken[base]) != family_root(w):
                if any(parent[k][1:] == (pre, "") for k in children.get(taken[base], [])):
                    return True
        return False

    def family_root(w):
        while w in parent:
            w = parent[w][0]
        return w

    def member_choice(root, m, codes, mine_):
        """(code, cost) for one word of a family whose root takes codes[root]: its
        family's code, or the code it has now with INCONSISTENT more a use, whichever
        costs less (a tie goes to the family). Code None: no code."""
        wm = weight(m) + 0.05
        cm, old = codes[m], code_of.get(m)
        follow = None
        if len(m) - len(cm) >= 2 and (m == root or free(cm, m) or owner.get(cm) in mine_):
            follow = wm * len(cm) + (wm if old and old != cm else 0)
            x = current.get(cm)                         # a word outside the family that has it now
            if x and x not in mine_ and cm not in fixed and cm != old:
                follow += (weight(x) + 0.05) * INCONSISTENT
        keep = None
        if m != root and old and old != cm and weight(m) > 0 and old not in taken and free(old, m) \
                and old not in codes.values() and not reads_as_other(old, m):
            keep = wm * len(old) + INCONSISTENT * wm
        if follow is not None and (keep is None or follow <= keep):
            return cm, follow
        if keep is not None:
            return old, keep
        if len(m) - len(cm) < 2:
            return None, 0.0                            # saves too little: typed in full, as now
        return None, (wm * len(old or m) + INCONSISTENT * wm) if (old or important(m)) else 0.0

    final, dropped, moved, lost, kept_own = {}, [], [], [], []
    for root in sorted(roots, key=lambda r: prio[r], reverse=True):
        if root in fixed_word:
            choice = fixed_word[root]
        else:
            # Pick the root's code by cost, in typed words: each word's code length
            # times how often you type it, one more per use for a code you would
            # relearn, and INCONSISTENT per word left out of its family.
            mine_ = [root] + fam[root]
            choice, best = None, None
            for c in candidates(root)[:60]:
                if not free(c, root) and owner.get(c) not in mine_:
                    continue
                if c in taken:
                    continue
                codes = derive(root, c)
                cost = sum(member_choice(root, m, codes, mine_)[1] for m in mine_)
                if best is None or cost < best[0] - 1e-9:
                    best = (cost, c)
            choice = best and best[1]
            if choice is None:                          # any letters of the word, in order
                more = usage_candidates(th, root, 3, {}, every=True) + usage_candidates(th, root, 4, {}, every=True)
                choice = next((c for c in more if len(root) - len(c) >= 2 and free(c, root)
                               and not reads_as_other(c, root)), None)
            if choice is None:
                if root in code_of:
                    lost.append(root)
                continue
        codes = derive(root, choice)
        mine_ = [root] + fam[root]
        for w in mine_:                                 # a word before the words made from it
            if w in fixed_word:
                continue
            if w != root:
                base, pre, end = parent[w]
                codes[w] = pre + codes[base] + end
            c = codes[w]
            if w != root:
                c2, _ = member_choice(root, w, codes, mine_)
                if c2 and c2 != c and c2 not in taken:
                    taken[c2] = final[c2] = w           # keeps the code it has: cheaper than following
                    codes[w] = c2                       # and its own endings follow that code
                    kept_own.append((w, c2, c))
                    continue
            if len(w) - len(c) < 2 or (w != root and not free(c, w)) or (w == root and c in taken and c not in fixed):
                if w in code_of:
                    dropped.append((w, code_of[w], c, taken.get(c)))
                continue
            taken[c] = w
            final[c] = w
            if code_of.get(w) != c:
                moved.append((w, code_of.get(w), c))

    # A word you type, or a common one, that its family's code cannot reach
    # (look lo, but log is a word, so looking is not log) keeps a code of its
    # own: never one that reads as another word's code plus an ending.
    placed = set(final.values())
    own = []
    for w, old, want, _ in sorted(dropped, key=lambda d: -weight(d[0]) - zipf[d[0]]):
        if w in placed or not (weight(w) > 0 or zipf[w] >= 3.5):
            continue
        for c in [old] + usage_candidates(th, w, 3, {}, every=True) + usage_candidates(th, w, 4, {}, every=True):
            if c and len(w) - len(c) >= 2 and free(c, w) and not reads_as_other(c, w):
                taken[c] = final[c] = w
                placed.add(w)
                own.append((w, old, c, want))
                if c != old:
                    moved.append((w, old, c))
                break

    out = {}
    for c, w in fixed.items():
        out[c] = {"word": w, "kind": kind[c]}
    for c, w in final.items():
        k = word_kind.get(w)
        if not k:
            root = w
            while root in parent:
                root = parent[root][0]
            k = "rule" if word_kind.get(root, "rule") == "rule" else "form"
        out[c] = {"word": w, "kind": k}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    report = os.environ.get("FAMILIES_REPORT")
    if report:
        json.dump({"moved": moved, "dropped": dropped, "lost": lost, "own": own, "kept_own": kept_own}, open(report, "w"), indent=0)
    new = sum(1 for _, old, _ in moved if old is None)
    print(f"families: {len(roots)} roots, {len(parent)} words follow another word's code; "
          f"{len(moved) - new} codes changed, {new} new; {len(kept_own)} words you type keep their own code "
          f"(following would cost more), {len(own)} keep one as their family's is taken, {len(dropped) - len(own)} lost theirs, {len(lost)} roots found no code")


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    cfg = os.path.dirname(here)
    if sys.argv[1:2] == ["--usage"]:
        write_usage(f"{here}/data/cmudict.dict", f"{cfg}/briefs.json", f"{here}/data/en_US.dic")
    elif sys.argv[1:2] == ["--families"]:
        families(f"{here}/hand-codes.json", f"{here}/rule-codes.json", f"{cfg}/briefs.json",
                 f"{here}/data/en_US.dic", f"{here}/data/cmudict.dict")
    elif sys.argv[1:2] == ["--espanso"]:
        main(f"{here}/data/cmudict.dict", f"{cfg}/briefs.json", f"{here}/rule-codes.json",
             10000, f"{here}/data/en_US.dic", f"{here}/hand-codes.json")
    else:
        main(*sys.argv[1:4], *(int(a) for a in sys.argv[4:5]), *sys.argv[5:7])
