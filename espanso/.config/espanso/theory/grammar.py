"""Phrase grammar: every 'pronoun + helper (+ not) + verb' phrase from one small table.

Source: ~/.config/espanso/grammar.json (edit that). build_gregg.py calls make()
on every build and adds the result to dictionary.json as kind "grammar", after
every other code: a phrase code never takes a code, word or token that is
already something else.

    code = pronoun + helper + [x for not] + [verb code]
    i + dx + kn = idxkn  I don't know        it + sl + b = itslb  it should be

The verb part is the verb's own code from dictionary.json (know = kn), or the
verb spelled out when it has none (see, get, go).

Chains (kind "chain"): a longer phrase you have typed is the codes you would
type for its parts, joined with no spaces. A part is a grammar phrase, else one
word's own code, else the word itself:
    ithk + wc = ithkwc  I think we can     iwn + you + to = iwnyouto  I want you to
Only phrases you typed at least chains.min_uses times get one (every build
counts ~/.claude/history.jsonl again, so the list grows as you type).

Run on its own (reads the live dictionary.json, writes nothing):
    python3 theory/grammar.py --grid      the slot table, to learn from
    python3 theory/grammar.py --check     what a build would add and leave out (writes no report)
    python3 theory/grammar.py --chains    the chains a build would make, most typed first
"""
import collections
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.dirname(HERE)
SPEC = os.path.join(CFG, "grammar.json")
REPORT = os.path.join(HERE, "grammar-report.txt")
HISTORY = os.path.expanduser("~/.claude/history.jsonl")
VOWELS = "aeiou"
CODE_KINDS = ("yours", "brief", "form", "rule")   # where a verb's own code can come from
WORD_KINDS = CODE_KINDS + ("contraction",)       # where a chain part's code can come from


def load_spec():
    with open(SPEC, encoding="utf-8") as f:
        return json.load(f)


def _inflect(word, suffix):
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
    raise ValueError(suffix)


def verb_form(lemma, info, form, person):
    if form == "base":
        return lemma
    if form == "present":
        return info.get("3s", _inflect(lemma, "s")) if person == "3s" else lemma
    if form == "pp":
        return info.get("pp", info.get("past", _inflect(lemma, "d")))
    if form == "ing":
        return info.get("ing", _inflect(lemma, "g"))
    raise ValueError(form)


def pick(table, person):
    return table.get(person, table["*"])


def verb_codes(spec, codes):
    """lemma -> its code: 'code' in grammar.json, else its shortest code in the
    dictionary, else the verb itself."""
    best = {}
    for code, e in codes.items():
        if e["kind"] in CODE_KINDS and " " not in e["word"]:
            w = e["word"]
            if w not in best or (len(code), code) < (len(best[w]), best[w]):
                best[w] = code
    return {v: info.get("code") or best.get(v) or v for v, info in spec["verbs"].items()}


def generate(spec, codes):
    """Every phrase the grammar makes: list of (code, phrase, rule), in table order."""
    neg = spec["negation"]
    vcode = verb_codes(spec, codes)
    out = [(code, phrase, "exception") for phrase, code in spec.get("exceptions", {}).items()]
    for pc, p in spec["pronouns"].items():
        person = p["person"]
        for hc, h in spec["helpers"].items():
            for negated in (False, True):
                if negated and "not" not in h:
                    continue
                aux = pick(h["not"] if negated else h["forms"], person) if hc else ""
                head = pc + hc + (neg if negated else "")
                rule = f"{pc}+{hc or '-'}{neg if negated else ''}"
                if hc:                                       # helper with no verb: I can, it isn't
                    out.append((head, f"{p['word']} {aux}", rule))
                    if "alt" in h:
                        alt = pc + pick(h["alt"], person) + (neg if negated else "")
                        out.append((alt, f"{p['word']} {aux}", rule + " alt"))
                if not p.get("verbs", True):
                    continue
                for lemma, info in spec["verbs"].items():
                    if "only" in info and hc not in info["only"]:
                        continue
                    if hc == "" and negated:
                        continue
                    if lemma == "be" and hc in ("", "d", "dd", "b", "ws"):
                        continue
                    form = h["verb"]
                    if form == "ing" and info.get("no_ing"):
                        continue
                    words = [p["word"]] + ([aux] if aux else []) + [verb_form(lemma, info, form, person)]
                    out.append((head + vcode[lemma], " ".join(words), f"{rule}+{lemma}"))
    return out + questions(spec, vcode)


def questions(spec, vcode):
    """Helper first: can I, is that, did you make; then the question words before them:
    what does, how does it. Same rows as generate()."""
    q = spec.get("questions")
    if not q:
        return []
    neg, exceptions, out, plain = spec["negation"], q.get("exceptions", {}), [], []
    for hc, h in q["helpers"].items():
        for pc, p in spec["pronouns"].items():
            if pc in h.get("skip", []):
                continue
            person = p["person"]
            for negated in (False, True):
                table = h.get("not", {}) if negated else h["forms"]
                aux = table.get(p["word"], table.get(person, table.get("*")))
                if not aux:
                    continue
                phrase, rule = f"{aux} {p['word']}", f"{hc}{neg if negated else ''}+{pc}"
                heads = [c + (neg if negated else "") + pc for c in (hc, h.get("alt")) if c]
                if phrase in exceptions:
                    heads = [exceptions[phrase]]
                out += [(head, phrase, rule) for head in heads]
                if negated:
                    continue
                plain.append((heads, phrase, rule))
                if pc not in q["verb_pronouns"] or pc in h.get("bare", []):
                    continue
                for lemma, info in spec["verbs"].items():
                    if lemma == "be" and h["verb"] != "base" or h["verb"] == "ing" and info.get("no_ing"):
                        continue
                    if lemma in ("be", "do") and aux in ("do", "does", "did"):
                        continue
                    out.append((heads[0] + vcode[lemma], f"{phrase} {verb_form(lemma, info, h['verb'], person)}",
                                f"{rule}+{lemma}"))
    for wc, w in q["words"].items():
        if wc == "_about":
            continue
        for hc, h in q["helpers"].items():
            for aux in dict.fromkeys(h["forms"].values()):
                for c in filter(None, (hc, h.get("alt"))):
                    out.append((w.get("alone", wc) + c, f"{w['word']} {aux}", f"{wc}+{c}"))
        for heads, phrase, rule in plain:
            for lead in dict.fromkeys((wc, w.get("alone", wc))):
                out.append((lead + heads[0], f"{w['word']} {phrase}", f"{wc}+{rule}"))
    return out


PLAN_PROMPT = "implement the following plan"     # text Claude Code writes itself, not you


def _segments(text):
    """The word runs of a prompt, original case kept: a run breaks at anything that is
    not a letter, an apostrophe or a space (so items-center, dark_mode, 5 and . all
    break it), and pasted text, images and paths are left out."""
    text = re.sub(r"\[pasted text[^\]]*\]|\[image[^\]]*\]|\S*/\S*", " . ", text.replace("\u2019", "'"), flags=re.I)
    for seg in re.split(r"[^A-Za-z' \t]+", text):
        toks = [t.strip("'") for t in seg.split()]
        toks = [t for t in toks if t and re.fullmatch(r"[A-Za-z]+(?:'[A-Za-z]+)?", t)]
        if toks:
            yield toks


def _prompts():
    if not os.path.exists(HISTORY):
        return
    with open(HISTORY, encoding="utf-8", errors="ignore") as f:
        for line in f:
            try:
                text = json.loads(line).get("display", "")
            except ValueError:
                continue
            if text and not text.startswith("/") and not text.lower().startswith(PLAN_PROMPT):
                yield text


def phrase_counts(max_n=5):
    """How often each 2..max_n word run occurs in what you typed into Claude Code."""
    counts = collections.Counter()
    for text in _prompts():
        for toks in _segments(text):
            toks = [t.lower() for t in toks]
            for n in range(2, max_n + 1):
                for i in range(len(toks) - n + 1):
                    counts[" ".join(toks[i:i + n])] += 1
    return counts


def chain_counts(max_n=6):
    """(runs, case): how many of your prompts hold each 2..max_n word run (a prompt you
    sent again counted once), and how you usually write each word (dubai -> Dubai)."""
    counts, forms, seen = collections.Counter(), collections.defaultdict(collections.Counter), set()
    for text in _prompts():
        if text in seen:
            continue
        seen.add(text)
        runs = set()
        for toks in _segments(text):
            for t in toks[1:]:                   # not the first word: it is capitalised anyway
                forms[t.lower()][t] += 1
            toks = [t.lower() for t in toks]
            for n in range(2, max_n + 1):
                for i in range(len(toks) - n + 1):
                    runs.add(" ".join(toks[i:i + n]))
        counts.update(runs)
    case = {}
    for low, c in forms.items():
        form, n = c.most_common(1)[0]
        if form != low and n * 2 >= sum(c.values()) and sum(c.values()) >= 2:
            case[low] = form
    return counts, case


def _edits(w):
    """w with two letters swapped, one letter dropped or one letter added: the usual typos."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    out = {w[:i] + w[i + 1] + w[i] + w[i + 2:] for i in range(len(w) - 1)}
    out |= {w[:i] + w[i + 1:] for i in range(len(w))}
    out |= {w[:i] + c + w[i:] for i in range(len(w) + 1) for c in letters}
    out.discard(w)
    return out


def chains(spec, codes, counts=None, words=frozenset()):
    """Every chain your history earns: list of (code, phrase, parts, uses), most used first.

    A chain holds at least one grammar phrase (chains.min_uses), or is
    chains.word_min_words or more plain words (chains.word_min_uses), and saves
    at least chains.min_saving keys; a code of chains.long_code letters or more
    needs chains.long_min_uses. A chain with a word that is not a word but one
    slip from one (teh, hwo, promt) is a typo and gets none. A chain inside a
    longer one you type almost as often (chains.keep_inner) is left to the longer one.

    Inside a chain a grammar part always means its grammar phrase, even where
    that code on its own is something else (wc is a shell command, so on its own
    'we can' is wcn; ithk + wc = ithkwc is still 'I think we can')."""
    cfg = spec.get("chains")
    if not cfg:
        return []
    max_n = cfg.get("max_words", 6)
    counts, case = chain_counts(max_n) if counts is None else counts
    clause = {}                                  # 'i think' -> ('ithk', 'I think')
    for code, phrase, _ in generate(spec, codes):
        clause.setdefault(phrase.lower(), (code, phrase))
    word = {}                                    # 'create' -> ('cr', 'create')
    for code, e in codes.items():
        w = e["word"]
        if e["kind"] in WORD_KINDS and " " not in w:
            k = w.lower()
            if k not in word or (len(code), code) < (len(word[k][0]), word[k][0]):
                word[k] = (code, w)
    longest = max(len(p.split()) for p in clause)
    typo = {}
    def is_typo(t):
        if t not in typo:
            typo[t] = (bool(words) and len(t) >= 3 and "'" not in t and t not in words and t not in word
                       and any(e in words for e in _edits(t)))
        return typo[t]
    out = []
    for run, uses in counts.items():
        toks = run.split()
        if any(is_typo(t) for t in toks):
            continue
        parts, i = [], 0
        while i < len(toks):
            for n in range(min(longest, len(toks) - i), 1, -1):
                k = " ".join(toks[i:i + n])
                if k in clause:
                    parts.append((*clause[k], True))
                    i += n
                    break
            else:
                t = toks[i]
                c, w = word.get(t, (t, t))
                if t == "i" or t.startswith("i'"):
                    w = "I" + t[1:]
                elif w == w.lower():
                    w = case.get(t, w)
                parts.append((c, w, False))
                i += 1
        if len(parts) < 2:
            continue
        has_clause = any(p[2] for p in parts)
        if has_clause and uses < cfg.get("min_uses", 2):
            continue
        if not has_clause and (uses < cfg.get("word_min_uses", 4) or len(toks) < cfg.get("word_min_words", 3)):
            continue
        code = "".join(p[0] for p in parts)
        phrase = " ".join(p[1] for p in parts)
        if len(phrase) - len(code) < cfg.get("min_saving", 3):
            continue
        if len(code) >= cfg.get("long_code", 99) and uses < cfg.get("long_min_uses", 0):
            continue
        out.append((code, phrase, "+".join(p[0] for p in parts), uses))
    keep = cfg.get("keep_inner", 0.9)
    outer = {}                                   # run -> most uses of a longer chain holding it
    for _, ph, _, u in out:
        toks = ph.lower().split()
        for i in range(len(toks)):
            for j in range(i + 2, len(toks) + 1):
                if j - i < len(toks):
                    k = " ".join(toks[i:j])
                    outer[k] = max(outer.get(k, 0), u)
    out = [c for c in out if outer.get(c[1].lower(), 0) < keep * c[3]]
    out.sort(key=lambda c: (-c[3], c[0]))
    return out


def make(codes, taken_triggers=(), never=(), cmds=(), words=(), counts=None, spec=None, report=True):
    """The phrase codes to add: {code: {"word", "kind": "grammar", "rule", "typed"?}}.

    codes           dictionary.json 'codes' as built so far (they all win, and a
                    phrase that already has one of them gets no grammar code)
    taken_triggers  every other espanso trigger (fixes, apostrophe tails)
    never           blocked words, extra_block, tokens you type as-is
    cmds, words     shell commands and dictionary words (a code must be neither)
    Writes theory/grammar-report.txt: every phrase left out, and why.
    """
    spec = spec or load_spec()
    counts = phrase_counts() if counts is None else counts
    min_uses = spec.get("min_uses", 0)
    never = set(never) | set(spec.get("skip", []))
    by_word = {}
    for c, e in codes.items():
        by_word.setdefault(e["word"].lower(), c)
    left_out, kept, taken, gram_of = [], {}, [], {}
    for code, phrase, rule in generate(spec, codes):
        used = counts.get(phrase.lower(), 0)
        beats = (code in codes and spec.get("beats_rule_codes") and codes[code]["kind"] == "rule"
                 and not codes[code].get("typed"))
        reason = (
            f"has your code {by_word[phrase.lower()]!r}" if phrase.lower() in by_word else
            f"code of {codes[code]['word']!r}" if code in codes and not beats else
            "another trigger" if code in taken_triggers else
            "never a code (blocked or typed as-is)" if code in never else
            "a shell command" if code in cmds else
            "a word" if code in words else
            "saves fewer than 2 keys" if len(phrase) - len(code) < 2 else
            f"typed {used} times, under min_uses {min_uses}" if used < min_uses else None)
        if reason is None and code in kept:
            other = kept[code]
            if used > other.get("typed", 0):
                left_out.append((other["rule"], code, other["word"], f"same code as {phrase!r}, typed more"))
            else:
                reason = f"same code as {other['word']!r}"
        prev = gram_of.get(phrase.lower())
        if reason is None and prev:
            if len(prev) <= len(code):
                reason = f"has the grammar code {prev!r}"
            else:
                left_out.append((kept[prev]["rule"], prev, phrase, f"has the grammar code {code!r}"))
                del kept[prev]
        if reason:
            left_out.append((rule, code, phrase, reason))
            continue
        if beats:
            taken.append((code, codes[code]["word"], phrase))
        entry = {"word": phrase, "kind": "grammar", "rule": rule}
        if used:
            entry["typed"] = used
        kept[code] = entry
        gram_of[phrase.lower()] = code
    # Chains: after every grammar code, and they never take a code from anything.
    chain_left, n_chain = [], 0
    chain_skip = set(spec.get("chains", {}).get("skip", []))
    words = set(words)
    for code, phrase, parts, uses in chains(spec, codes, words=words):
        low = code.lower().replace("'", "")
        reason = (
            f"has your code {by_word[phrase.lower()]!r}" if phrase.lower() in by_word else
            f"code of {codes[code]['word']!r}" if code in codes else
            f"{kept[code]['kind']} code of {kept[code]['word']!r}" if code in kept else
            "in chains.skip (a name you type as-is)" if code in chain_skip else
            "a word with two letters swapped (a typo you might make)" if "'" not in code and len(code) >= 4
                and any(low[:i] + low[i + 1] + low[i] + low[i + 2:] in words for i in range(len(low) - 1)) else
            "another trigger" if code in taken_triggers else
            "never a code (blocked or typed as-is)" if code in never else
            "a shell command" if code in cmds else
            "a word" if code in words else None)
        if reason:
            chain_left.append((code, phrase, reason))
            continue
        kept[code] = {"word": phrase, "kind": "chain", "rule": parts, "typed": uses}
        n_chain += 1
    if not report:
        return kept, left_out
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write(f"Phrase grammar ({SPEC}): {len(kept)} codes made, {len(left_out)} left out.\n"
                f"A phrase that already has a code of yours gets no grammar or chain code;\n"
                f"one left out below still has its other code (see 'already has').\n\n")
        if taken:
            f.write(f"Rule codes the grammar took ({len(taken)}; those words, never typed by you, now have no code):\n")
            for code, word, phrase in sorted(taken):
                f.write(f"{code:12} {phrase:32} was {word!r}\n")
            f.write("\nLeft out:\n")
        for rule, code, phrase, why in sorted(left_out, key=lambda r: (r[3], r[1])):
            has = by_word.get(phrase.lower())
            f.write(f"{code:12} {phrase:32} {why}{f'  (already has {has})' if has else ''}\n")
        if spec.get("chains"):
            f.write(f"\nChains: {n_chain} made from phrases in your history, {len(chain_left)} left out:\n")
            for code, phrase, why in sorted(chain_left, key=lambda r: (r[2], r[0])):
                f.write(f"{code:16} {phrase:40} {why}\n")
    return kept, left_out


def grid(spec, codes):
    vcode = verb_codes(spec, codes)
    neg = spec["negation"]
    out = ["PHRASE GRAMMAR   code = pronoun + helper + (' = not) + verb", ""]
    out.append("pronouns   " + "   ".join(f"{c} {p['word']}" for c, p in spec["pronouns"].items()))
    out.append("")
    out.append("helper   (I / it / we)                          with ' (not)")
    for hc, h in spec["helpers"].items():
        if not hc:
            continue
        f = lambda t, p: pick(t, p)
        yes = " / ".join(dict.fromkeys(f(h["forms"], p) for p in ("1s", "3s", "1p")))
        no = " / ".join(dict.fromkeys(f(h["not"], p) for p in ("1s", "3s", "1p")))
        after = {"base": "verb", "pp": "verb-ed/-en", "ing": "verb-ing"}[h["verb"]]
        out.append(f"  {hc:4} {yes + ' + ' + after:42} {hc + neg:5} {no}")
    out.append("  (none) plain present: i+kn = I know, it+kn = it knows")
    out.append("")
    out.append("verbs (their own codes)")
    items = [f"{vcode[v]:>5} {v}" for v in spec["verbs"]]
    for i in range(0, len(items), 4):
        out.append("  " + "   ".join(f"{x:18}" for x in items[i:i + 4]).rstrip())
    out.append("")
    ex = [("i", "d", True, "know"), ("w", "c", False, "see"), ("it", "sl", False, "be"),
          ("ty", "h", False, "create"), ("i", "b", False, "work"), ("y", "wd", True, "need")]
    out.append("examples")
    for pc, hc, n, v in ex:
        p, h, info = spec["pronouns"][pc], spec["helpers"][hc], spec["verbs"][v]
        aux = pick(h["not" if n else "forms"], p["person"])
        out.append(f"  {pc + hc + (neg if n else '') + vcode[v]:10} {p['word']} {aux} {verb_form(v, info, h['verb'], p['person'])}")
    return "\n".join(out)


def _live_codes():
    with open(os.path.join(CFG, "dictionary.json"), encoding="utf-8") as f:
        return {c: e for c, e in json.load(f)["codes"].items() if e["kind"] not in ("grammar", "chain")}


if __name__ == "__main__":
    codes = _live_codes()
    if "--grid" in sys.argv:
        print(grid(load_spec(), codes))
    elif "--chains" in sys.argv:
        spec = load_spec()
        sys.path.insert(0, CFG)
        import build_gregg as bg
        cs = chains(spec, codes, words=bg.dictionary_words())
        print(f"{len(cs)} chains from your history (before the checks a build makes)")
        for code, phrase, parts, uses in cs[:int(sys.argv[-1]) if sys.argv[-1].isdigit() else 40]:
            print(f"  {uses:4}  {code:16} {phrase:40} {parts}")
    elif "--check" in sys.argv:
        spec = load_spec()
        made = generate(spec, codes)
        sys.path.insert(0, CFG)
        import build_gregg as bg                   # the same checks a build makes
        with open(os.path.join(HERE, "typed-tokens.json"), encoding="utf-8") as f:
            typed = set(json.load(f)["tokens"])
        kept, left = make(codes, never=bg.blocked_words() | bg.EXTRA_BLOCK | typed,
                          cmds=bg.shell_commands() - bg.ALLOW, words=bg.dictionary_words(), spec=spec,
                          report=False)
        seen = sum(1 for e in kept.values() if e.get("typed"))
        uses = sum(e.get("typed", 0) for e in kept.values())
        print(f"{len(made)} phrases from the grammar: {len(kept)} would get a code, {len(left)} left out "
              f"(see {REPORT}). {seen} of them appear in your history, {uses} times in all.")
        top = sorted(kept.items(), key=lambda kv: -kv[1].get("typed", 0))[:25]
        for c, e in top:
            print(f"  {c:10} {e['word']:28} typed {e.get('typed', 0)}")
    else:
        print(__doc__)
