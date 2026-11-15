# vim: ft=zsh
# PATH and environment
#
# Note: API keys and other secrets live in ~/.zshenv -> $ZDOTDIR/.secrets (gitignored).

# PATH additions
export PATH="$HOME/.local/share/cargo/bin:$PATH"          # Rust / cargo
export PATH="${ASDF_DATA_DIR:-$HOME/.asdf}/shims:$PATH"   # asdf shims

# Composio CLI
export COMPOSIO_INSTALL_DIR="$HOME/.composio"
export PATH="$COMPOSIO_INSTALL_DIR:$PATH"

# Use nvim as the man pager (overrides the `less` default from ~/.zshenv)
export MANPAGER='nvim +Man!'


# Bun completion
[ -s "$HOME/.bun/_bun" ] && source "$HOME/.bun/_bun"
