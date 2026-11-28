#!/usr/bin/env bash
# Install niri-kitty-dropdown for the current user. No sudo required.
set -euo pipefail

root=$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)
bin_dir=${HOME}/.local/bin
scripts_dir=${HOME}/.config/niri/scripts
unit_dir=${HOME}/.config/systemd/user
enable_systemd=1

if [[ ${1:-} == "--no-systemd" ]]; then
    enable_systemd=0
fi

mkdir -p "$bin_dir" "$scripts_dir" "$unit_dir"

backup_regular_file() {
    local path=$1
    if [[ -e $path && ! -L $path ]]; then
        local backup="${path}.bak.$(date +%Y%m%d%H%M%S)"
        mv -- "$path" "$backup"
        echo "backed up $path -> $backup"
    fi
}

backup_regular_file "$scripts_dir/kitty-dropdown"
backup_regular_file "$bin_dir/niri-kitty-dropdown"

# Generate local launchers instead of symlinking into the source tree. This
# keeps the hotkey/systemd entry points on the local filesystem (important when
# the project lives on a network mount) and lets the source tree move freely.
cat > "$bin_dir/niri-kitty-dropdown" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$root/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m niri_kitty_dropdown "\$@"
EOF
chmod 755 "$bin_dir/niri-kitty-dropdown"

cat > "$scripts_dir/kitty-dropdown" <<EOF
#!/usr/bin/env bash
set -euo pipefail
if [[ \$# -eq 0 ]]; then
    set -- --toggle
fi
exec "$bin_dir/niri-kitty-dropdown" "\$@"
EOF
chmod 755 "$scripts_dir/kitty-dropdown"

ln -sfn "$root/systemd/niri-kitty-dropdown.service" \
    "$unit_dir/niri-kitty-dropdown.service"

echo "installed:"
echo "  $scripts_dir/kitty-dropdown"
echo "  $bin_dir/niri-kitty-dropdown"
echo "  $unit_dir/niri-kitty-dropdown.service -> $root/systemd/niri-kitty-dropdown.service"

if ! command -v kitty >/dev/null 2>&1; then
    echo "warning: kitty not found in PATH" >&2
fi
if ! command -v niri >/dev/null 2>&1; then
    echo "warning: niri not found in PATH" >&2
fi
if ! python3 -c 'import PySide6' >/dev/null 2>&1; then
    echo "warning: PySide6 is not importable; the tray mode will not work." >&2
    echo "         Install python-pyside6 (Arch) or PySide6 via pip." >&2
fi

if [[ $enable_systemd -eq 1 ]]; then
    systemctl --user daemon-reload
    systemctl --user enable --now niri-kitty-dropdown.service
    echo "enabled niri-kitty-dropdown.service"
    echo "If a manually started tray instance is already running, run:"
    echo "  systemctl --user restart niri-kitty-dropdown.service"
else
    echo "systemd unit linked but not enabled (--no-systemd)."
fi

cat <<EOF

Next steps:
  - Keep the niri bind (SUPER+F12 by default):
      Mod+F12 { spawn "${scripts_dir}/kitty-dropdown"; }

  - Make sure this window rule exists in config.kdl:
      window-rule {
          match app-id=r#"^kitty-dropdown\$"#
          open-floating true
          default-floating-position x=0 y=0 relative-to="top"
          default-column-width { proportion 1.0; }
          default-window-height { proportion 0.85; }
      }

  - Logs: \${XDG_STATE_HOME:-\$HOME/.local/state}/niri-kitty-dropdown/
EOF
