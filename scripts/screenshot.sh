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
  niri msg action screenshot-window --write-to-disk false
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
    --action="edit=Edit in Swappy" \
    --wait) || true

  if [ "$action" = "edit" ]; then
    swappy -f "$TEMP_FILE" \
      -o "$SCREENSHOT_DIR/swappy-$TIMESTAMP.png"
  fi

  rm -f "$TEMP_FILE"
}

case "${1:-}" in
  monitor) screenshot_monitor ;;
  window)  screenshot_window ;;
  area)    screenshot_area ;;
  *)       echo "Usage: $0 {monitor|window|area}" >&2; exit 1 ;;
esac
