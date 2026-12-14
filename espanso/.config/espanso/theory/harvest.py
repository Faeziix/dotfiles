"""Read your own typing, so the codes fit it. Writes two files:

  typed-tokens.json  tokens you type as-is (xdg, vars, cta): never used as a code
  my-words.json      words you use often: given a code if they have none

Source: the prompts you typed into Claude Code (~/.claude/history.jsonl).
typed-tokens.json only reads prompts from before the shorthand existed: later
text is already expanded, so a short token there may be a code that did not
fire. my-words.json reads everything, since expanded text is real words.

Run:  theory/.venv/bin/python -I theory/harvest.py
then python3 build_gregg.py, which rebuilds the codes. The words you type most get the
shortest codes, so a re-run can move a code when one word overtakes another
(and a new entry in typed-tokens.json can take a code away): re-run this rarely.
"""
import collections
import datetime
import difflib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
HISTORY = os.path.expanduser("~/.claude/history.jsonl")
SHORTHAND_START = datetime.datetime(2026, 11, 9)     # first day of the briefs
TOKEN_MIN = 3            # typed-tokens.json: typed at least this often
TOKEN_MAX_LEN = 7        # no code is longer
WORD_MIN = 8             # my-words.json: used at least this often...
WORD_MIN_4 = 25          # ...or this often for a 4-letter word (2-letter codes are scarce)
WORD_MIN_NEW = 12        # ...or this often for a word no dictionary has (names, tools)


def prompts():
    for line in open(HISTORY, encoding="utf-8", errors="ignore"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        text = re.sub(r"\[(Pasted text|Image)[^\]]*\]", "", d.get("display", ""))
        if text.startswith("/") or len(text) > 1500:
            continue
        yield d.get("timestamp", 0), re.findall(r"(?<![a-z'])[a-z]+(?![a-z'])", text.lower())


def dictionary():
    with open(os.path.join(HERE, "data", "cmudict.dict"), encoding="utf-8") as f:
        return {line.split()[0] for line in f if line.strip()}


def blocked():
    with open(os.path.join(HERE, "blocked.json"), encoding="utf-8") as f:
        return {w.lower() for w in json.load(f)["words"]}


def main():
    cutoff = SHORTHAND_START.timestamp() * 1000
    before, every = collections.Counter(), collections.Counter()
    for stamp, tokens in prompts():
        every.update(tokens)
        if stamp < cutoff:
            before.update(tokens)

    tokens = [(w, n) for w, n in before.most_common() if n >= TOKEN_MIN and 2 <= len(w) <= TOKEN_MAX_LEN]
    out = os.path.join(HERE, "typed-tokens.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"_about": "Tokens you type as-is (from your prompts before the shorthand existed): never used as a code. "
                             "Written by theory/harvest.py; add words for good to blocked.json.",
                   "tokens": dict(tokens)}, f, indent=0)
    print(f"wrote {len(tokens)} tokens to {out}")

    known, mine = dictionary(), blocked()
    real = [w for w, n in every.items() if w in known and n >= WORD_MIN]
    words = []
    for w, n in every.most_common():
        if len(w) < 4 or n < (WORD_MIN_4 if len(w) == 4 else WORD_MIN) or w in mine:
            continue
        if w not in known:
            if n < WORD_MIN_NEW:
                continue
            # A slip of a word you type more often (chagne, seperate, udpate) is not a word.
            if any(every[x] >= n for x in difflib.get_close_matches(w, real, n=3, cutoff=0.8)):
                continue
        words.append((w, n))
    out = os.path.join(HERE, "my-words.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"_about": "Words you use often, with how often you typed them. Written by theory/harvest.py; "
                             "any the rules leave without a code get one.",
                   "words": dict(words)}, f, indent=0)
    print(f"wrote {len(words)} words to {out}")


if __name__ == "__main__":
    main()
