# Project: niri config

## Overview
- **Type**: Dotfiles — niri compositor config with DankMaterialShell (DMS) as the shell
- **Stack**: niri (KDL config), DMS / dms-shell 1.6.3 (Quickshell/QML), Artix Linux
- **Package Manager**: bun (for any JS tooling)
- **Started**: 2026-10-19 (this file)

## Architecture Decisions
- DMS writes its own generated KDL into `dms/*.kdl`, which `config.kdl` includes.
- DMS shell settings (bar, Dank Island, etc.) live in `~/.config/DankMaterialShell/settings.json`, outside this repo. DMS reloads that file live, so no restart is needed.
- The DMS QML shell is embedded in the `dms` binary. `dms run` unpacks it read-only to `/run/user/$UID/danklinux-shell/<rev>/`. `/usr/share/quickshell/dms` is NOT the live source.
- To patch DMS, add a unified diff (paths relative to the shell root, `-p1`) to `dms-patches/`. niri starts DMS through `scripts/dms-run-patched`, not `dms run --daemon`. The script builds a patched copy of the shell in `~/.local/share/dms-patched-shell/<dms-version>-<patch-hash>/` and runs it via `DMS_SHELL_DIR`. It rebuilds automatically when DMS updates or a patch changes. If a patch stops applying, it sends a critical notification and runs DMS unpatched.

## Preferences & Rules
- Notifications must never block scrolling or clicking the focused window.

## Patterns & Conventions
- Back up files before risky edits as `<file>.bak-YYYY-MM-DD`.
- `niri msg layers` lists layer-shell surfaces by namespace. Use it to find invisible layers that steal input.

## Learnings & Corrections
- Dank Island with `islandNotificationExpand: true` auto-expands for each notification. While the island is expanded, DMS shows a full-screen `dms:dankisland:dismiss` layer that takes every click and scroll (scrolls switch workspaces). That made windows unscrollable.
  ❌ Turning off `islandNotificationExpand` → the user prefers the expanded notification card. Don't trade away features they use to work around a bug.
  ✅ `dms-patches/island-notification-passes-input-through.patch` hides the dismiss layer while the island shows a notification. Notifications still time out on their own.
- Dank Island's expanded card only rendered the first notification action, so the screenshot notification's "Edit in Swappy" button never appeared (only Save).
  ❌ Opening swappy straight away for window screenshots → the user wants the notification and to choose Edit only when they need it.
  ✅ `dms-patches/island-notification-shows-every-action.patch` renders one button per action.
- After a DMS restart, any `notify-send --wait` from the old instance hangs forever (the new server never signals it). Run `pkill -x notify-send` after restarting DMS.

## Dependencies & Tooling
- dms-shell 1.6.3, quickshell (`qs`), niri

## Component Registry
- `scripts/` — helper scripts used by binds (workspace launcher, screenshot)
- `scripts/dms-run-patched` — starts DMS with the patches in `dms-patches/` applied

## API & Data Layer
- n/a

## Current State
- Dank Island notification input-blocking fixed with a DMS patch (2026-10-19).
- Dank Island shows every notification action button, so screenshot notifications offer Save and Edit (2026-10-26).
