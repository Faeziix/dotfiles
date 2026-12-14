"""Build your shorthand: one dictionary, `dictionary.json`, and the espanso file made from it.

Inputs, all JSON:
  briefs.json                 your hand-picked codes, phrases, fixes and endings (edit this)
  theory/my-words.json        the words you type and how often (theory/harvest.py writes it)
  theory/typed-tokens.json    what you type as-is, never a code (harvest.py)
  theory/blocked.json         words never to use as a code (edit this)
  theory/extra-words.json     extra words to give a code (edit this)

Steps: your most-typed words get the shortest codes (theory.py --usage ->
theory/usage-codes.json); then the briefs that still fit, with their endings; then
every other common word by the rules (theory.py -> theory/rule-codes.json); last,
each word that is another word plus an ending or re-/un-/dis- takes that word's code
plus the ending or prefix letters (theory.py --families -> theory/final-codes.json;
briefs.json not_derived lists the words that only look like that). The result is
dictionary.json, which every tool reads (brief, short, the hint overlay,
the practice app), and match/shorthand.yml, the only file espanso loads.

Run:  python3 ~/.config/espanso/build_gregg.py
"""
import json
import os
import subprocess
import sys
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
DICTIONARY = os.path.join(HERE, "dictionary.json")
ESPANSO_FILE = os.path.join(HERE, "match", "shorthand.yml")
HAND_CODES = os.path.join(HERE, "theory", "hand-codes.json")
RULE_CODES = os.path.join(HERE, "theory", "rule-codes.json")
FINAL_CODES = os.path.join(HERE, "theory", "final-codes.json")
GRAMMAR = os.path.join(HERE, "grammar.json")
# The files the shorthand lived in before dictionary.json: removed on a build.
OLD_FILES = [os.path.join(HERE, "match", n) for n in ("gregg.yml", "theory.yml", "fixes.yml")]


def _config():
    with open(os.path.join(HERE, "briefs.json"), encoding="utf-8") as f:
        return json.load(f)


_CFG = _config()
SHORT = dict(_CFG["short"])
BRIEFS = {**_CFG["briefs"], **_CFG.get("phrases", {}), **SHORT}
FIXES = dict(_CFG["fixes"])
FORMS = dict(_CFG["forms"])
SAVES_ONE = set(_CFG["saves_one"])
ALLOW = set(_CFG["allow"])
EXTRA_BLOCK = set(_CFG["extra_block"])
# Endings that follow an apostrophe. The apostrophe is not a word separator
# (see config/default.yml), so each brief gets these forms written out:
# te's -> there's, ty've -> they've.
TAILS = ("s", "d", "ll", "ve", "re")

VOWELS = "aeiou"


def inflect(word, suffix):
    """English spelling for word + suffix (s, d, g, l)."""
    if suffix == "s":
        if word.endswith("y") and word[-2] not in VOWELS:
            return word[:-1] + "ies"
        if word.endswith(("s", "x", "z", "ch", "sh")):
            return word + "es"
        return word + "s"
    if suffix == "d":
        if word.endswith("e"):
            return word + "d"
        if word.endswith("y") and word[-2] not in VOWELS:
            return word[:-1] + "ied"
        return word + "ed"
    if suffix == "g":
        if word.endswith("e") and not word.endswith("ee"):
            return word[:-1] + "ing"
        return word + "ing"
    if suffix == "r":
        if word.endswith("e"):
            return word + "r"
        if word.endswith("y") and word[-2] not in VOWELS:
            return word[:-1] + "ier"
        return word + "er"
    if suffix == "m":
        return word + "ment"
    if suffix == "l":
        if word.endswith("le"):
            return word[:-1] + "y"
        if word.endswith("y"):
            return word[:-1] + "ily"
        if word.endswith("ic"):
            return word + "ally"
        return word + "ly"
    raise ValueError(suffix)



CONTRACTION_TAILS = {"s", "t", "d", "m", "ll", "re", "ve"}

# Which finger presses each key (US QWERTY, touch typing). Two different keys
# in a row on one finger are slow, about as slow as an extra keystroke.
FINGER = {k: f for f, keys in {"Lpinky": "qaz", "Lring": "wsx", "Lmiddle": "edc",
          "Lindex": "rfvtgb", "Rindex": "yhnujm", "Rmiddle": "ik", "Rring": "ol",
          "Rpinky": "p"}.items() for k in keys}


def same_finger(code):
    """The same-finger pairs in a code, e.g. 'rt' in 'srtn'."""
    return [code[i:i + 2] for i in range(len(code) - 1)
            if code[i] != code[i + 1] and FINGER.get(code[i]) == FINGER.get(code[i + 1]) != None]


def shell_commands():
    """Commands, plus your zsh aliases, functions and builtins (`z dir`, `l`)."""
    out = subprocess.run(["bash", "-c", "compgen -c"], capture_output=True,
                         text=True).stdout
    zsh = subprocess.run(["zsh", "-ic", "print -l ${(k)aliases} ${(k)functions} ${(k)builtins}"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    return {c.strip().lower() for c in (out + zsh).split()}


def dictionary_words():
    words = set()
    for path in ["/usr/share/dict/cracklib-small", "/usr/share/dict/words"]:
        if os.path.exists(path):
            with open(path, errors="ignore") as f:
                words |= {w.strip().lower() for w in f}
    return words


def blocked_words():
    """Words you type as-is (theory/blocked.json): never a code."""
    path = os.path.join(HERE, "theory", "blocked.json")
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as f:
        return {w.lower() for w in json.load(f)["words"]}


def apostrophe_splits_words():
    """True while ' is one of espanso's word separators (it is by default)."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "default.yml")
    with open(path) as f:
        seps = (yaml.safe_load(f) or {}).get("word_separators")
    return seps is None or "'" in seps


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


def theory_python():
    here = os.path.dirname(os.path.abspath(__file__))
    py = os.path.join(here, "theory", ".venv", "bin", "python")
    if not os.access(py, os.X_OK):
        sys.exit(f"{py} does not run, so nothing was rebuilt.\n"
                 f"  fix: cd {here}/theory && uv venv --clear .venv && "
                 "uv pip install --python .venv/bin/python wordfreq pyyaml")
    return py, os.path.join(here, "theory", "theory.py")


def usage_codes():
    """word -> code for the words you type most (theory.py --usage)."""
    py, script = theory_python()
    r = subprocess.run([py, "-I", script, "--usage"], capture_output=True, text=True)
    if r.returncode:
        sys.exit("your words' codes NOT rebuilt:\n" + r.stderr.strip())
    print(r.stdout.strip())
    with open(os.path.join(os.path.dirname(script), "usage-codes.json")) as f:
        return json.load(f)


def main(usage=None):
    usage = usage or {}
    cmds, words, mine = shell_commands(), dictionary_words(), blocked_words()
    split = apostrophe_splits_words()
    problems = []
    for code, word in BRIEFS.items():
        if code in mine:
            problems.append(f"{code}: in theory/blocked.json")
        if code in EXTRA_BLOCK:
            problems.append(f"{code}: blocked")
        if code in cmds and code not in ALLOW:
            problems.append(f"{code}: is a shell command")
        if code in words and code not in SHORT:
            problems.append(f"{code}: is a dictionary word")
        if split and code in CONTRACTION_TAILS:
            problems.append(f"{code}: ends contractions (don't, it's)")
        if len(word) - len(code) < (1 if code in SAVES_ONE else 2):
            problems.append(f"{code}: saves fewer than 2 keys")
    seen = {}
    for code, word in BRIEFS.items():
        if word in seen:
            problems.append(f"{word}: has two codes ({seen[word]}, {code})")
        seen[word] = code
    for code in FORMS:
        if code not in BRIEFS:
            problems.append(f"{code}: in FORMS but not a brief")
    for wrong in FIXES:
        if wrong in BRIEFS:
            problems.append(f"{wrong}: both a fix and a brief")
        if wrong in mine or wrong in EXTRA_BLOCK or wrong in cmds:
            problems.append(f"{wrong}: a fix for something you type as-is")
    if problems:
        print("\n".join(problems))
        sys.exit(1)
    slow = [f"{c} ({w}: {','.join(same_finger(c))})" for c, w in BRIEFS.items() if same_finger(c)]
    if slow:
        print(f"same-finger pairs in {len(slow)} briefs (slower to type; pick another code if one fits):")
        print("  " + ", ".join(slow))

    # Your most-typed words come first: a brief gives way when its word got
    # another code, or its code went to another word.
    by_code = {c: w for w, c in usage.items()}
    briefs = {c: w for c, w in BRIEFS.items() if usage.get(w, c) == c and by_code.get(c, w) == w}
    # n't and 's follow their word's new code (should = sl: shdnt -> slnt).
    hand_code = {w: c for c, w in BRIEFS.items()}
    for code, word in list(briefs.items()):
        for tail, add in (("n't", "nt"), ("'s", "z")):
            base = word[:-len(tail)]
            if word.endswith(tail) and base in usage and hand_code.get(base, "") + add == code:
                new = usage[base] + add
                if new != code and not (new in briefs or new in by_code or new in cmds or new in words
                                        or new in mine or new in EXTRA_BLOCK):
                    del briefs[code]
                    briefs[new] = word
    dropped = len(BRIEFS) - len(briefs)

    # Add suffixed forms, skipping any that would clash.
    every = {**briefs, **by_code}
    codes_of = {w: c for c, w in every.items()}
    skipped = []
    for code, suffixes in FORMS.items():
        if code not in briefs:
            continue
        for sfx in suffixes:
            new_code, new_word = code + sfx, inflect(BRIEFS[code], sfx)
            if every.get(new_code) == new_word:
                continue                      # already a brief (srtnl)
            reason = (
                f"used by {every[new_code]!r}" if new_code in every else
                f"{new_word!r} already has {codes_of[new_word]!r}" if new_word in codes_of else
                "blocked" if new_code in EXTRA_BLOCK or new_code in mine else
                "shell command" if new_code in cmds else
                "dictionary word" if new_code in words else None)
            if reason:
                skipped.append(f"  {new_code} -> {new_word}: {reason}")
                continue
            every[new_code] = new_word
            codes_of[new_word] = new_code
    if skipped:
        print("skipped suffix forms:\n" + "\n".join(skipped))

    # What each code is, for dictionary.json
    kinds = {}
    for code, word in every.items():
        kinds[code] = ("yours" if code in by_code else "phrase" if " " in word else
                       "contraction" if "'" in word else "brief" if code in briefs else "form")
    print(f"{len(every)} hand codes ({len(by_code)} for your most-typed words, {len(briefs)} briefs"
          f"{f' ({dropped} gave way)' if dropped else ''}, "
          f"{len(every) - len(set(briefs) | set(by_code))} suffixed)")

    # Fixes, and each brief before 's 'd 'll 've 're (only needed while the
    # apostrophe is not a separator; with it, the brief expands at the ').
    fixes = {w: r for w, r in FIXES.items() if w not in every}
    tails = {} if split else {f"{code}'{t}": f"{word}'{t}" for code, word in every.items()
                              if " " not in word and "'" not in word for t in TAILS}
    with open(HAND_CODES, "w", encoding="utf-8") as f:
        json.dump({"codes": every, "kinds": kinds, "fixes": fixes, "tails": tails}, f, ensure_ascii=False)
    return every, kinds, fixes, tails


def write_outputs(every, kinds, fixes, tails):
    """dictionary.json (every code, what it is and how often you type its word) and
    match/shorthand.yml (the same codes as espanso matches)."""
    # Every code as the family pass left it (theory.py --families): the hand codes
    # and the rule codes, each word following the word it is made from.
    with open(FINAL_CODES, encoding="utf-8") as f:
        final = json.load(f)
    path = os.path.join(HERE, "theory", "my-words.json")
    typed = json.load(open(path, encoding="utf-8"))["words"] if os.path.exists(path) else {}
    codes = {c: {"word": e["word"], "kind": e["kind"]} for c, e in final.items()}
    # Each hand code before 's 'd 'll 've 're, from the codes as they are now.
    if tails:
        tails = {f"{code}'{t}": f"{e['word']}'{t}" for code, e in codes.items() if e["kind"] != "rule"
                 and " " not in e["word"] and "'" not in e["word"] for t in TAILS}
    for e in codes.values():
        if e["word"] in typed:
            e["typed"] = typed[e["word"]]
    fixes = {w: r for w, r in fixes.items() if w not in codes}
    codes.update(grammar_codes(codes, tails, fixes))
    # Grammar codes first: the hint overlay and the practice app keep the LAST code
    # they read for a phrase, so where you have a hand code for it too (ih, idnk),
    # yours is the one they show and teach.
    made = ("grammar", "chain")
    order = sorted(c for c in codes if codes[c]["kind"] in made) + \
        sorted(c for c in codes if codes[c]["kind"] not in made)
    lines = ['{', '  "version": 1,', f'  "built": {json.dumps(time.strftime("%Y-%m-%d %H:%M"))},',
             '  "about": "Your shorthand, generated by build_gregg.py from briefs.json and the rules: edit briefs.json, not this. '
             'kind: yours (your most-typed words, shortest first), brief, phrase, contraction, form (a hand code plus an ending or prefix), '
             'rule (made by the rules from the word\'s letters), grammar (a phrase made by grammar.json: pronoun + helper + not + verb), chain (a phrase you typed, as the codes of its parts joined: ithk + wc = ithkwc). A word that is another word plus an ending or re-/un-/dis- '
             'takes that word\'s code plus the ending or prefix letters (gn generate: gns, gnd, rgn regenerate, rgnr regeneration). '
             'typed: how often you typed the word.",',
             '  "codes": {']
    # one code per line, so the file reads (and greps) as a list
    for i, code in enumerate(order):
        lines.append(f'    {json.dumps(code)}: {json.dumps(codes[code], ensure_ascii=False)}' + ("," if i + 1 < len(order) else ""))
    lines.append('  },')
    lines.append('  "fixes": {')
    fx = sorted(fixes)
    for i, w in enumerate(fx):
        lines.append(f'    {json.dumps(w)}: {json.dumps(fixes[w], ensure_ascii=False)}' + ("," if i + 1 < len(fx) else ""))
    lines.append('  }')
    lines.append('}')
    tmp = DICTIONARY + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, DICTIONARY)

    pairs = sorted((c, e["word"]) for c, e in codes.items()) + sorted({**tails, **fixes}.items())
    tmp = ESPANSO_FILE + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("# Your shorthand for espanso, generated by build_gregg.py from dictionary.json.\n"
                "# Do not edit: edit briefs.json and rebuild. Capitalised code (Mk or MK) -> capitalised word.\n")
        yaml.safe_dump({"matches": espanso_matches(pairs)}, f, sort_keys=False, width=120, allow_unicode=True)
    # espanso loads every .yml in match/: the old files go first, so no code is there twice
    for old in OLD_FILES:
        if os.path.exists(old):
            os.remove(old)
    os.replace(tmp, ESPANSO_FILE)
    kinds_n = {}
    for e in codes.values():
        kinds_n[e["kind"]] = kinds_n.get(e["kind"], 0) + 1
    print(f"wrote {len(codes)} codes {dict(sorted(kinds_n.items()))} and {len(fixes)} fixes to {DICTIONARY}")
    print(f"wrote {len(pairs)} espanso matches ({len(tails)} apostrophe forms) to {ESPANSO_FILE}")


def grammar_codes(codes, tails, fixes):
    """The phrase grammar (grammar.json, made by theory/grammar.py), filled in last:
    a phrase code never takes a code, trigger, word or token that is already something."""
    if not os.path.exists(GRAMMAR):
        return {}
    sys.path.insert(0, os.path.join(HERE, "theory"))
    import grammar
    with open(os.path.join(HERE, "theory", "typed-tokens.json"), encoding="utf-8") as f:
        typed = set(json.load(f)["tokens"])
    made, left = grammar.make(codes, taken_triggers=set(tails) | set(fixes),
                              never=blocked_words() | EXTRA_BLOCK | typed,
                              cmds=shell_commands() - ALLOW, words=dictionary_words())
    gram = [e for e in made.values() if e["kind"] == "grammar"]
    seen = sum(1 for e in gram if e.get("typed"))
    print(f"phrase grammar: {len(gram)} codes ({seen} of them phrases you have typed), "
          f"{len(left)} left out, {len(made) - len(gram)} chains: see {grammar.REPORT}")
    return made


def rebuild_theory():
    """Code every other word by the rules (theory/rule-codes.json), around the hand codes;
    then make every family's codes agree (theory/final-codes.json)."""
    py, script = theory_python()
    for step, what in (("--espanso", "the rule codes"), ("--families", "the family codes")):
        r = subprocess.run([py, "-I", script, step], capture_output=True, text=True)
        if r.returncode:
            sys.exit(f"{what} were NOT rebuilt:\n" + r.stderr.strip())
        print(r.stdout.strip())


if __name__ == "__main__":
    # (a path argument, as older instructions give, is ignored: the outputs are fixed)
    hand = main(usage_codes())
    rebuild_theory()
    write_outputs(*hand)
