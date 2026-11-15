# Gregg Hints

Shows the Gregg brief for a word you just typed out in full, anywhere on the
desktop, as a small pill in the top-right corner of the focused screen:

    government → gv

- `gregg-watch.c` reads keyd's virtual keyboard (read-only, never grabbed) and
  walks a lexicon tree (trie) of the brief words, one node per keystroke.
  About 2 MB of RAM, no other processes.
- `GreggHints.qml` is a DMS daemon plugin. It runs the helper and draws the
  pill on the overlay layer: no focus, clicks pass through, fades after 5 s.

Briefs come from `~/.config/espanso/match/gregg.yml` and are re-read within
5 seconds of the file changing.

What does not get a hint: briefs you used (espanso's typing is recognised and
skipped), pasted text, words inside code or URLs (`my-government-var`,
`example.com`), text typed while the Persian layout is active, and words
started right after a click or arrow key (the cursor position is unknown).

Rebuild after editing the C file:

    cc -O2 -Wall -o gregg-watch gregg-watch.c

Test the logic without a keyboard (`<gap-ms> <text>` per line; `\b`
backspace, `\n` enter, `\x` arrow key, `\c` click, `\w` Ctrl+W):

    printf '80 the government said \n' | ./gregg-watch -t
