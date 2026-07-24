#!/usr/bin/env bash
set -euo pipefail

SCREENSHOT_DIR="$HOME/Pictures/Screenshots"
TIMESTAMP=$(date +%Y%m%d-%H%M%S)
TEMP_FILE="/tmp/screenshot-$TIMESTAMP.png"

mkdir -p "$SCREENSHOT_DIR"

screenshot_monitor() {
  local output full_output
  full_output=$(niri msg focused-output)
  output=$(echo "$full_output" | head -1 | sed 's/.*(\(.*\))/\1/')
  grim -o "$output" "$TEMP_FILE"
  wl-copy < "$TEMP_FILE"
  handle_notification
}

screenshot_window() {
  local before after i
  before=$(wl-paste --type image/png 2>/dev/null | sha256sum | cut -d' ' -f1) || before=""

  niri msg action screenshot-window --write-to-disk false

  for i in $(seq 1 100); do
    after=$(wl-paste --type image/png 2>/dev/null | sha256sum | cut -d' ' -f1) || after=""
    if [ -n "$after" ] && [ "$after" != "$before" ]; then
      break
    fi
    sleep 0.05
  done

  wl-paste --type image/png > "$TEMP_FILE"
  handle_notification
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
