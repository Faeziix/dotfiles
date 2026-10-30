#!/usr/bin/env bash
set -euo pipefail

SCREENSHOT_DIR="$HOME/Pictures/Screenshots"
TIMESTAMP=$(date +%Y%m%d-%H%M%S)
TEMP_FILE="/tmp/screenshot-$TIMESTAMP.png"

mkdir -p "$SCREENSHOT_DIR"

# Use niri's own screenshot actions rather than grim: grim goes through
# wlr-screencopy, which niri reports as a screencast, and DMS then holds
# Do Not Disturb for a few seconds and swallows the notification popup.
screenshot_monitor() {
  niri_capture screenshot-screen --show-pointer false
  handle_notification
}

screenshot_window() {
  niri_capture screenshot-window
  handle_notification
}

niri_capture() {
  local before after i
  before=$(wl-paste --type image/png 2>/dev/null | sha256sum | cut -d' ' -f1) || before=""

  niri msg action "$@" --write-to-disk false

  for i in $(seq 1 100); do
    after=$(wl-paste --type image/png 2>/dev/null | sha256sum | cut -d' ' -f1) || after=""
    if [ -n "$after" ] && [ "$after" != "$before" ]; then
      break
    fi
    sleep 0.05
  done

  wl-paste --type image/png > "$TEMP_FILE"
}

screenshot_area() {
  local region
  region=$(slurp) || exit 0
  grim -g "$region" "$TEMP_FILE"
  wl-copy < "$TEMP_FILE"
  swappy -f "$TEMP_FILE"
  rm -f "$TEMP_FILE"
}

handle_notification() {
  local action
  action=$(notify-send \
    --app-name="Screenshot" \
    --icon=image-x-generic \
    "Screenshot captured" \
    "Copied to clipboard" \
    --action="save=Save" \
    --action="edit=Edit in Swappy" \
    --wait) || true

  case "$action" in
    save)
      cp -- "$TEMP_FILE" "$SCREENSHOT_DIR/Screenshot-$TIMESTAMP.png"
      notify-send --app-name="Screenshot" --icon=image-x-generic \
        "Screenshot saved" "$SCREENSHOT_DIR/Screenshot-$TIMESTAMP.png"
      ;;
    edit)
      swappy -f "$TEMP_FILE" \
        -o "$SCREENSHOT_DIR/swappy-$TIMESTAMP.png"
      ;;
  esac

  rm -f "$TEMP_FILE"
}

case "${1:-}" in
  monitor) screenshot_monitor ;;
  window)  screenshot_window ;;
  area)    screenshot_area ;;
  *)       echo "Usage: $0 {monitor|window|area}" >&2; exit 1 ;;
esac
