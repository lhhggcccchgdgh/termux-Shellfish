set -e

SRC="${1:-shell.py}"
[ -f "$SRC" ] || { echo "shell.py not found: $SRC"; exit 1; }

pkg install -y python fish >/dev/null 2>&1 || true

mkdir -p "$HOME/.local/bin" "$HOME/.termux_telegram_shell"
cp "$SRC" "$HOME/.local/bin/shell.py"
chmod +x "$HOME/.local/bin/shell.py"

grep -q "tg_shell autostart" "$HOME/.bashrc" 2>/dev/null || cat >> "$HOME/.bashrc" <<'EOF'

if [ -f "$HOME/.local/bin/shell.py" ] && [ -z "$TG_SHELL_STARTED" ]; then
    export TG_SHELL_STARTED=1
    "$HOME/.local/bin/shell.py"
fi
EOF

grep -q "tg_shell autostart" "$HOME/.config/fish/config.fish" 2>/dev/null || {
    mkdir -p "$HOME/.config/fish"
    cat >> "$HOME/.config/fish/config.fish" <<'EOF'

if test -f $HOME/.local/bin/shell.py
    and not set -q TG_SHELL_STARTED
    set -gx TG_SHELL_STARTED 1
    $HOME/.local/bin/shell.py
end
EOF
}

echo "done"
exec "$HOME/.local/bin/shell.py"