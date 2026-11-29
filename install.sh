#!/usr/bin/env bash
# Install niri-kitty-dropdown for the current user. No sudo required.
set -euo pipefail

root=$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)
bin_dir=${HOME}/.local/bin
lib_dir=${HOME}/.local/lib/niri-kitty-dropdown
scripts_dir=${HOME}/.config/niri/scripts
unit_dir=${HOME}/.config/systemd/user
enable_systemd=0
lib_only=0

for arg in "$@"; do
    case $arg in
        --systemd) enable_systemd=1 ;;
        --no-systemd) enable_systemd=0 ;;
        --lib-only)
            lib_only=1
            enable_systemd=0
            ;;
        -h|--help)
            cat <<EOF
Usage: ./install.sh [--systemd] [--lib-only]

Copies the Python package into ~/.local/lib/niri-kitty-dropdown, installs
~/.local/bin/niri-kitty-dropdown and the hotkey wrapper, and prints the
niri autostart line.  The checkout is only needed to install or update;
the installed app does not reference it.  The tray is normally started by
niri's own autostart.

  --systemd      also link and enable niri-kitty-dropdown.service
                 (only useful if your niri session reaches
                 graphical-session.target)
  --no-systemd   do not install or enable the unit (default)
  --lib-only     only copy the package into ~/.local/lib; leave the
                 launchers to dotfiles/stow management
EOF
            exit 0
            ;;
        *)
            echo "unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

mkdir -p "$bin_dir" "$lib_dir" "$scripts_dir"

backup_regular_file() {
    local path=$1
    if [[ -e $path && ! -L $path ]]; then
        local backup
        backup="${path}.bak.$(date +%Y%m%d%H%M%S)"
        mv -- "$path" "$backup"
        echo "backed up $path -> $backup"
    fi
}

write_launcher() {
    local path=$1
    local tmp="${path}.tmp.$$"
    cat > "$tmp" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$lib_dir\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m niri_kitty_dropdown "\$@"
EOF
    chmod 755 "$tmp"
    mv -f -- "$tmp" "$path"
}

write_wrapper() {
    local path=$1
    local tmp="${path}.tmp.$$"
    cat > "$tmp" <<EOF
#!/usr/bin/env bash
set -euo pipefail
if [[ \$# -eq 0 ]]; then
    set -- --toggle
fi
exec "$bin_dir/niri-kitty-dropdown" "\$@"
EOF
    chmod 755 "$tmp"
    mv -f -- "$tmp" "$path"
}

# Install a self-contained copy of the package under ~/.local/lib. The
# checkout may live on a network mount, or be moved/deleted later; the
# installed app must keep working from local files.
find "$lib_dir" -mindepth 1 -maxdepth 1 -type d \
    -name '.niri_kitty_dropdown.*' -exec rm -rf {} +
staging=$(mktemp -d "$lib_dir/.niri_kitty_dropdown.XXXXXX")
cp -a "$root/src/niri_kitty_dropdown/." "$staging/"
find "$staging" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$staging" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete
chmod 755 "$staging"
rm -rf "$lib_dir/niri_kitty_dropdown"
mv -- "$staging" "$lib_dir/niri_kitty_dropdown"
cp -f "$root/LICENSE" "$lib_dir/LICENSE"

if [[ $lib_only -eq 1 ]]; then
    echo "installed:"
    echo "  $lib_dir/niri_kitty_dropdown"
    echo "launchers left untouched (--lib-only)."
else
    backup_regular_file "$scripts_dir/kitty-dropdown"
    backup_regular_file "$bin_dir/niri-kitty-dropdown"

    # Replace symlinks atomically instead of writing through them; the dotfiles
    # package may point the launcher at a checkout.
    write_launcher "$bin_dir/niri-kitty-dropdown"
    write_wrapper "$scripts_dir/kitty-dropdown"

    echo "installed:"
    echo "  $lib_dir/niri_kitty_dropdown"
    echo "  $scripts_dir/kitty-dropdown"
    echo "  $bin_dir/niri-kitty-dropdown"
fi

if [[ $enable_systemd -eq 1 ]]; then
    mkdir -p "$unit_dir"
    ln -sfn "$root/systemd/niri-kitty-dropdown.service" \
        "$unit_dir/niri-kitty-dropdown.service"
    systemctl --user daemon-reload
    systemctl --user enable --now niri-kitty-dropdown.service
    echo "  $unit_dir/niri-kitty-dropdown.service -> $root/systemd/niri-kitty-dropdown.service"
    echo "enabled niri-kitty-dropdown.service"
else
    if [[ -L $unit_dir/niri-kitty-dropdown.service ]]; then
        echo "note: an existing systemd unit is installed:" >&2
        echo "  $unit_dir/niri-kitty-dropdown.service" >&2
        echo "To switch to niri autostart, run:" >&2
        echo "  systemctl --user disable --now niri-kitty-dropdown.service" >&2
        echo "  rm -f $unit_dir/niri-kitty-dropdown.service" >&2
        echo "  systemctl --user daemon-reload" >&2
    fi
    echo "systemd unit not installed (use --systemd if you want it)."
fi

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

if [[ $lib_only -eq 0 ]]; then
cat <<EOF

Next steps:
  - Add the tray to niri's autostart. If you use niri-autostart.sh with its
    start_bg helper:
      start_bg sh -c 'exec "\$HOME/.local/bin/niri-kitty-dropdown" >/dev/null 2>&1'
    Or directly in config.kdl:
      spawn-at-startup "sh" "-c" "exec \$HOME/.local/bin/niri-kitty-dropdown >/dev/null 2>&1"

    The tray lock makes this idempotent, and the hotkey starts the tray on
    demand if it is not already running.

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
fi
