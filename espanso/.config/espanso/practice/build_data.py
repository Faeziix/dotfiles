"""Build data.json for the Shorthand Practice app from your live espanso setup.

Run after changing briefs or the theory (build_gregg.py does not call this):
    ~/.config/espanso/theory/.venv/bin/python -I ~/.config/espanso/practice/build_data.py

Row format: [word, rank, code, how, detail, clash]
  how: b brief, bs brief+ending, c core rule, m more consonants, v vowel added
  detail: prefix|lead|sounds(dot-separated: th.r)|endings(comma)|stem|n
  clash: why the plain code was not used ("prft: taken by profit"), or ""
"""
import json
import os
import subprocess
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.dirname(HERE)
TH = os.path.join(CFG, "theory")


def load_briefs():
    with open(os.path.join(CFG, "briefs.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    return {**cfg["briefs"], **cfg.get("phrases", {}), **cfg["short"]}


def main():
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "theory.json")
        subprocess.run([os.path.join(TH, ".venv", "bin", "python"), "-I", os.path.join(TH, "theory.py"),
                        os.path.join(TH, "data", "cmudict.dict"), os.path.join(CFG, "briefs.json"), out,
                        "10000", os.path.join(TH, "data", "en_US.dic"), os.path.join(TH, "hand-codes.json")],
                       check=True, capture_output=True)
        rows = json.load(open(out))["rows"]

    briefs = load_briefs()
    brief_code = {w: c for c, w in briefs.items()}
    with open(os.path.join(CFG, "dictionary.json"), encoding="utf-8") as f:
        entries = json.load(f)["codes"]
    live = {c: e["word"] for c, e in entries.items()}  # exactly what espanso expands
    gregg = {c for c, e in entries.items() if e["kind"] != "rule"}

    out_rows, seen = [], set()

    usage_path = os.path.join(TH, "usage-codes.json")
    usage = json.load(open(usage_path)) if os.path.exists(usage_path) else {}

    def brief_row(w, r, c):
        if w in brief_code or usage.get(w) == c:    # hand-picked, or one of your most-typed words
            return [w, r, c, "b", "", ""]
        base = c[:-1]
        if base in briefs:                          # agrd = agr + d
            return [w, r, c, "bs", f"|||{c[-1]}|{briefs[base]}|", ""]
        return [w, r, c, "b", "", ""]

    # Words whose code follows the word they are made from (theory.py --families):
    # that word's code plus the ending or the prefix (gns = gn generate + s, rgn = r + gn).
    import sys
    sys.path.insert(0, TH)
    import theory
    rank = {r["w"]: r["r"] for r in rows}
    code_of = {}
    for c, w in live.items():
        if w.isalpha() and (w not in code_of or len(c) < len(code_of[w])):
            code_of[w] = c
    bases = {w for w, c in code_of.items() if len(c) > 1}
    with open(os.path.join(CFG, "briefs.json"), encoding="utf-8") as f:
        skip = set(json.load(f).get("not_derived", []))

    def family_row(w, r, c):
        p = theory.family_parent(w, bases - {w}, None, skip)
        if p and p[1] + code_of.get(p[0], "\0") + p[2] == c:
            base, pre, end = p
            return [w, r, c, "bs", f"{pre}|||{end}|{base}|", ""]
        return None

    for r in rows:
        c, w = r.get("c"), r["w"]
        if not c or live.get(c) != w:
            continue                                # only codes espanso really has
        how = r["how"]
        row = family_row(w, r["r"], c)
        if row:
            pass
        elif how == "brief":
            row = brief_row(w, r["r"], c)
        elif how == "yours":                        # from your own word list: no rule to show
            row = [w, r["r"], c, "b", "", ""]
        else:
            p = r["parts"]
            sfx = ",".join(p.get("suffix") or [])
            if how == "brief+suffix":
                row = [w, r["r"], c, "bs", f"|||{sfx}|{p.get('stem') or ''}|", ""]
            else:
                key = {"core": "c", "more consonants": "m", "vowel added": "v", "kept": "k", "fewer letters": "k", "silent gh": "k"}[how]
                sounds = p.get("sounds") or list(p.get("cons") or "")
                detail = "|".join([p.get("prefix") or "", p.get("lead") or "", ".".join(sounds),
                                   sfx, p.get("stem") or "", str(p.get("n") or "")])
                row = [w, r["r"], c, key, detail, (r.get("first") or [""])[0]]
        out_rows.append(row)
        seen.add(c)

    for c, w in sorted(live.items()):
        if c in seen or not w.isalpha():
            continue
        row = family_row(w, rank.get(w, 99999), c)
        if row:
            out_rows.append(row)
            seen.add(c)

    # Anything espanso has that the word list missed (rare briefs): put at the end.
    for c, w in sorted(live.items()):
        if c not in seen:
            out_rows.append(brief_row(w, rank.get(w, 99999), c) if c in gregg else [w, rank.get(w, 99999), c, "c", "", ""])

    out_rows.sort(key=lambda x: (x[1], x[0]))
    data = {"built": time.strftime("%Y-%m-%d %H:%M"), "rows": out_rows}
    with open(os.path.join(HERE, "data.json"), "w") as f:
        json.dump(data, f, separators=(",", ":"))
    print(f"wrote {len(out_rows)} codes to {os.path.join(HERE, 'data.json')}")


if __name__ == "__main__":
    main()
