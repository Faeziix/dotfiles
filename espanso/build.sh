#!/bin/sh
# Build the patched espanso and install it as ~/.local/bin/espanso (niri starts
# that one, not the espanso-wayland-git package's /usr/bin/espanso).
#
# Upstream espanso at a fixed commit, plus the patches in ./patches, applied in
# the order below (each one is a diff on top of the ones before it):
#   ctrl-backspace         Ctrl+Backspace clears the match buffer
#   separator-in-place     a word match leaves its separator on screen
#   key-release-poll       waits for keys to be released before injecting
#   app-info-cache         asks niri for the focused app every 10 s, not 400 ms
#   shift-backspace-undo   Shift+Backspace undoes an expansion (Wayland)
#   typed-after-separator  keys typed during an expansion are not lost
#   shift-space-literal    Shift+Space types a space that never expands
#   vim-mode               keys pressed in vi normal mode (in kitty) never expand
#   mod-shortcut-clears    a Mod (Super) or Alt shortcut ends the word being typed
#   undo-live-shift        Shift+Backspace undo checks whether Shift is down now
#   ctrl-shortcut-clears   a Ctrl shortcut (Ctrl+W) ends the word without expanding it
#   retype-window          on Monkeytype, which blocks arrows, the space is retyped
#
# Needs git and cargo. Usage:
#   ./build.sh               clone into a temp dir, build, install, restart espanso
#   BUILD_ONLY=1 ./build.sh  stop after the build and print the binary's path
# ESPANSO_REPO (a URL or a local clone) and CARGO_TARGET_DIR are passed through.
set -eu

COMMIT=80d9e353
PATCHES="ctrl-backspace separator-in-place key-release-poll app-info-cache
shift-backspace-undo typed-after-separator shift-space-literal vim-mode
mod-shortcut-clears undo-live-shift ctrl-shortcut-clears
retype-window"

here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/espanso-build.XXXXXX")
src=$work/espanso

git clone -q "${ESPANSO_REPO:-https://github.com/espanso/espanso}" "$src"
git -C "$src" checkout -q "$COMMIT"
for patch in $PATCHES; do
  git -C "$src" apply --3way "$here/patches/espanso-$patch.patch"
done

(cd "$src" && cargo build --release -p espanso --no-default-features \
  --features modulo,vendored-tls,wayland)
binary=${CARGO_TARGET_DIR:-$src/target}/release/espanso

if [ "${BUILD_ONLY:-0}" = 1 ]; then
  echo "built $binary"
  exit 0
fi

# A plain cp over the running binary fails with "Text file busy": copy next to
# it, then rename over it.
mkdir -p "$HOME/.local/bin"
target=$HOME/.local/bin/espanso
if [ -e "$target" ]; then
  cp "$target" "$target.bak-$(date +%Y-%m-%d-%H%M%S)"
fi
cp "$binary" "$target.new"
mv "$target.new" "$target"
echo "installed $target"

if pgrep -x espanso >/dev/null; then
  pkill -x espanso || true
  sleep 1
  setsid -f "$target" daemon >/dev/null 2>&1
  echo "restarted espanso"
fi
rm -rf "$work"
