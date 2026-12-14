#!/usr/bin/env bash
# Set a machine up from this repo.
#
#   ./bootstrap.sh            run every step
#   ./bootstrap.sh links      only link configs into $HOME
#   ./bootstrap.sh packages   only install the core desktop packages (packages/core.txt)
#   ./bootstrap.sh packages-all  install everything recorded from the PC (large)
#   ./bootstrap.sh system     only keyd config, services, login shell
#   ./bootstrap.sh check      change nothing, report what each step would do
#
# Safe to run again: existing files are never overwritten. Anything in the way
# is reported, and moved aside only for niri and dms (to <name>.pre-dotfiles).
# To replace what is in the way, name a place to move it to:
#   BACKUP_DIR=~/pre-sync-backup ./bootstrap.sh links
set -euo pipefail

readonly REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly HOST_NAME="$(cat /etc/hostname 2>/dev/null || uname -n)"
readonly REQUIRED_PACMAN_REPOS=(extra chaotic-aur)
DRY_RUN=0

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
run()  { if [ "$DRY_RUN" = 1 ]; then note "would run: $*"; else "$@"; fi; }
did()  { [ "$DRY_RUN" = 1 ] || note "$*"; }

# --- links -------------------------------------------------------------------

# Link one repo path into $HOME. Never overwrites: a different file already
# there is reported and left alone.
link_path() {
  local source_path=$1 target_path=$2
  if [ -L "$target_path" ] && [ "$(readlink -f "$target_path")" = "$(readlink -f "$source_path")" ]; then
    return 0
  fi
  if [ -e "$target_path" ] || [ -L "$target_path" ]; then
    if [ -z "${BACKUP_DIR:-}" ]; then
      warn "kept existing $target_path (not linked to $source_path)"
      return 0
    fi
    local backup_path="$BACKUP_DIR/${target_path#"$HOME"/}"
    run mkdir -p "$(dirname "$backup_path")"
    if ! run mv "$target_path" "$backup_path"; then
      warn "kept existing $target_path (could not move it, check its owner)"
      return 0
    fi
    did "moved old $target_path to $backup_path"
  fi
  run mkdir -p "$(dirname "$target_path")"
  run ln -s "$source_path" "$target_path"
  did "linked $target_path"
}

# Link every entry of a repo directory into the matching $HOME directory.
link_children() {
  local source_dir=$1 target_dir=$2 entry
  [ -d "$source_dir" ] || return 0
  for entry in "$source_dir"/* "$source_dir"/.[!.]*; do
    [ -e "$entry" ] || continue
    link_path "$entry" "$target_dir/$(basename "$entry")"
  done
}

# niri and dms are linked as whole directories so files DMS rewrites
# (colors, binds, settings) stay inside the repo. A real directory already in
# place is moved aside first.
link_whole_dir() {
  local source_dir=$1 target_dir=$2
  if [ -d "$target_dir" ] && [ ! -L "$target_dir" ]; then
    local backup_dir="$target_dir.pre-dotfiles"
    if [ -e "$backup_dir" ]; then
      warn "kept existing $target_dir ($backup_dir is already there, move it away first)"
      return 0
    fi
    run mv "$target_dir" "$backup_dir"
    did "moved old $target_dir to $backup_dir"
    if [ "$DRY_RUN" = 1 ]; then note "would run: ln -s $source_dir $target_dir"; return 0; fi
  fi
  link_path "$source_dir" "$target_dir"
}

# Monitor layout differs per machine, so outputs.kdl is not tracked. Seed it
# from hosts/<hostname>/, falling back to hosts/default/.
seed_niri_host_files() {
  local niri_dir="$REPO_DIR/niri/.config/niri" host_dir
  host_dir="$niri_dir/hosts/$HOST_NAME"
  [ -d "$host_dir" ] || host_dir="$niri_dir/hosts/default"
  if [ ! -e "$niri_dir/outputs.kdl" ]; then
    run cp "$host_dir/outputs.kdl" "$niri_dir/outputs.kdl"
    did "created niri outputs.kdl from ${host_dir##*/hosts/}"
  fi
  if [ ! -e "$niri_dir/dms/outputs.kdl" ]; then
    run cp "$host_dir/dms-outputs.kdl" "$niri_dir/dms/outputs.kdl"
    did "created niri dms/outputs.kdl from ${host_dir##*/hosts/}"
  fi
}

# DMS stores two absolute paths in its JSON settings. They are committed with
# the PC's home directory, so point them at this machine's home.
fix_dms_home_paths() {
  local dms_dir="$REPO_DIR/dms/.config/dms"
  [ "$HOME" = /home/faezix ] && return 0
  grep -q '/home/faezix/' "$dms_dir/settings.json" "$dms_dir/plugin_settings.json" || return 0
  run sed -i "s|/home/faezix/|$HOME/|g" "$dms_dir/settings.json" "$dms_dir/plugin_settings.json"
  did "pointed DMS settings at $HOME"
}

step_links() {
  say "Linking configs into $HOME"
  fix_dms_home_paths
  if [ -f "$REPO_DIR/.gitmodules" ] && [ -z "$(ls -A "$REPO_DIR/configs/.config/nvim" 2>/dev/null)" ]; then
    run git -C "$REPO_DIR" submodule update --init --recursive ||
      warn "some submodules could not be fetched (nvim needs the github-personal SSH key)"
  fi
  seed_niri_host_files
  link_whole_dir "$REPO_DIR/niri/.config/niri" "$HOME/.config/niri"
  link_whole_dir "$REPO_DIR/dms/.config/dms" "$HOME/.config/dms"
  # Whole directory too: build_gregg.py rewrites dictionary.json and match/ in place.
  link_whole_dir "$REPO_DIR/espanso/.config/espanso" "$HOME/.config/espanso"
  link_path "$HOME/.config/dms" "$HOME/.config/DankMaterialShell"
  link_children "$REPO_DIR/configs/.config" "$HOME/.config"
  link_path "$REPO_DIR/kitty/.config/kitty" "$HOME/.config/kitty"
  link_children "$REPO_DIR/bin/.local/bin" "$HOME/.local/bin"
  link_children "$REPO_DIR/fonts/.local/share/fonts" "$HOME/.local/share/fonts"
  link_path "$REPO_DIR/scripts/.scripts" "$HOME/.scripts"
  command -v fc-cache >/dev/null && run fc-cache -f >/dev/null 2>&1 || true
}

# --- packages ----------------------------------------------------------------

# Package names from a list file, minus comments and (off the PC) pc-only ones.
wanted_packages() {
  local list_file=$1
  if [ "$HOST_NAME" = "PC" ]; then
    grep -vE '^\s*(#|$)' "$list_file"
  else
    grep -vE '^\s*(#|$)' "$list_file" |
      grep -vxFf <(grep -vE '^\s*(#|$)' "$REPO_DIR/packages/pc-only.txt")
  fi
}

check_pacman_repos() {
  local repo missing=()
  for repo in "${REQUIRED_PACMAN_REPOS[@]}"; do
    grep -q "^\[$repo\]" /etc/pacman.conf || missing+=("$repo")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    warn "pacman repos missing from /etc/pacman.conf: ${missing[*]}"
    warn "enable them first (artix-archlinux-support for extra, https://aur.chaotic.cx for chaotic-aur)"
    return 1
  fi
}

# Install every package named on stdin: from the pacman repos when it is
# there, otherwise from the AUR.
install_packages() {
  local wanted missing from_repos from_aur
  wanted=$(sort -u)
  # pacman -T also counts a package as present when another one provides it
  # (hyprpicker-git for hyprpicker), which avoids install conflicts.
  # shellcheck disable=SC2086
  missing=$(pacman -T $wanted | sort -u || true)
  if [ -z "$missing" ]; then
    note "nothing to install"
    return 0
  fi
  from_repos=$(comm -12 <(echo "$missing") <(pacman -Slq | sort -u))
  from_aur=$(comm -23 <(echo "$missing") <(pacman -Slq | sort -u))
  if [ -n "$from_repos" ]; then
    note "from the repos ($(echo "$from_repos" | wc -l)): $(echo $from_repos)"
    # shellcheck disable=SC2086
    run sudo pacman -S --needed --noconfirm $from_repos
  fi
  if [ -n "$from_aur" ]; then
    note "from the AUR ($(echo "$from_aur" | wc -l)): $(echo $from_aur)"
    # One at a time, so one broken AUR build does not stop the rest.
    local package failed=()
    for package in $from_aur; do
      run paru -S --needed --noconfirm --skipreview "$package" || failed+=("$package")
    done
    [ "${#failed[@]}" -gt 0 ] && warn "AUR packages that failed to build: ${failed[*]}"
  fi
  return 0
}

step_packages() {
  say "Installing the core desktop packages"
  check_pacman_repos || return 1
  command -v paru >/dev/null || run sudo pacman -S --needed --noconfirm paru
  wanted_packages "$REPO_DIR/packages/core.txt" | install_packages
}

step_packages_all() {
  say "Installing every package recorded from the PC"
  check_pacman_repos || return 1
  cat <(wanted_packages "$REPO_DIR/packages/native.txt") <(wanted_packages "$REPO_DIR/packages/aur.txt") |
    install_packages
}

# --- system ------------------------------------------------------------------

step_system() {
  say "System setup (keyd, services, shell)"
  local keyd_source="$REPO_DIR/system/etc/keyd/default.conf"
  if ! cmp -s "$keyd_source" /etc/keyd/default.conf 2>/dev/null; then
    [ -e /etc/keyd/default.conf ] && run sudo cp -p /etc/keyd/default.conf /etc/keyd/default.conf.pre-dotfiles
    run sudo install -Dm644 "$keyd_source" /etc/keyd/default.conf
    did "installed /etc/keyd/default.conf"
  fi

  # On OpenRC the login manager must start niri inside its own D-Bus session.
  # The pacman hook re-applies this after every niri upgrade.
  local hook_source="$REPO_DIR/system/etc/pacman.d/hooks/niri-session-fix.hook"
  local niri_session=/usr/share/wayland-sessions/niri.desktop
  local niri_exec='Exec=dbus-launch --exit-with-session niri --session'
  if ! cmp -s "$hook_source" /etc/pacman.d/hooks/niri-session-fix.hook 2>/dev/null; then
    run sudo install -Dm644 "$hook_source" /etc/pacman.d/hooks/niri-session-fix.hook
    did "installed the niri session pacman hook"
  fi
  if [ -f "$niri_session" ] && ! grep -qxF "$niri_exec" "$niri_session"; then
    run sudo sed -i "s|^Exec=.*|$niri_exec|" "$niri_session"
    did "set the niri login session to: ${niri_exec#Exec=}"
  fi

  local service runlevel
  while read -r service runlevel; do
    case $service in '' | '#'*) continue ;; esac
    if [ ! -e "/etc/init.d/$service" ]; then
      warn "no init script for $service, skipped"
    elif ! rc-update show "$runlevel" | grep -qw "$service"; then
      run sudo rc-update add "$service" "$runlevel"
    fi
  done < "$REPO_DIR/packages/services.txt"

  local group
  for group in input i2c; do
    getent group "$group" >/dev/null && ! id -nG | grep -qw "$group" &&
      run sudo usermod -aG "$group" "$USER"
  done
  if [ "$(getent passwd "$USER" | cut -d: -f7)" != /usr/bin/zsh ] && [ -x /usr/bin/zsh ]; then
    run sudo chsh -s /usr/bin/zsh "$USER"
  fi
  return 0
}

# --- main --------------------------------------------------------------------

main() {
  local step=${1:-all}
  case $step in
    links) step_links ;;
    packages) step_packages ;;
    packages-all) step_packages_all ;;
    system) step_system ;;
    check) DRY_RUN=1; step_packages || true; step_links; step_system ;;
    all) step_packages; step_links; step_system ;;
    *) echo "usage: $0 [all|links|packages|packages-all|system|check]" >&2; exit 2 ;;
  esac
  say "Done ($step)"
}

main "$@"
