#!/usr/bin/env bash
# Install kitty-dropdown for the current user. No sudo required.
set -euo pipefail

root=$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)
bin_dir=${HOME}/.local/bin
lib_dir=${HOME}/.local/lib/kitty-dropdown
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

Copies the Python package into ~/.local/lib/kitty-dropdown, installs
~/.local/bin/kitty-dropdown and the niri hotkey wrapper, and builds the
optional native X11 tray helper ~/.local/bin/kitty-dropdown-tray (used by
i3).  Supports niri, KDE Plasma, i3 and Sway.  The checkout is only needed
to install or update; the installed app does not reference it.

  --systemd      also link and enable kitty-dropdown.service
                 (only useful if your niri session reaches
                 graphical-session.target)
  --no-systemd   do not install or enable the unit (default)
  --lib-only     only copy the package into ~/.local/lib and build the
                 tray helper; leave the launchers to dotfiles/stow control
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
exec python3 -m kitty_dropdown "\$@"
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
exec "$bin_dir/kitty-dropdown" "\$@"
EOF
    chmod 755 "$tmp"
    mv -f -- "$tmp" "$path"
}

# Install a self-contained copy of the package under ~/.local/lib. The
# checkout may live on a network mount, or be moved/deleted later; the
# installed app must keep working from local files.
find "$lib_dir" -mindepth 1 -maxdepth 1 -type d \
    -name '.kitty_dropdown.*' -exec rm -rf {} +
staging=$(mktemp -d "$lib_dir/.kitty_dropdown.XXXXXX")
cp -a "$root/src/kitty_dropdown/." "$staging/"
find "$staging" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$staging" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete
chmod 755 "$staging"
rm -rf "$lib_dir/kitty_dropdown"
mv -- "$staging" "$lib_dir/kitty_dropdown"
cp -f "$root/LICENSE" "$lib_dir/LICENSE"

# Native X11/XEmbed tray helper for the i3 backend.  Optional: if the C
# compiler or libX11 headers are missing, the hotkey still works and the Qt
# SNI tray remains available for niri, Plasma and Sway.
tray_built=0
backup_regular_file "$bin_dir/kitty-dropdown-tray"
cc_bin=$(command -v cc || command -v gcc || true)
if [[ -n $cc_bin && -r $root/tray/kitty-dropdown-tray.c ]]; then
    if "$cc_bin" -std=c99 -O2 -Wall -Wextra \
        -o "$bin_dir/kitty-dropdown-tray" \
        "$root/tray/kitty-dropdown-tray.c" -lX11; then
        chmod 755 "$bin_dir/kitty-dropdown-tray"
        tray_built=1
    else
        rm -f "$bin_dir/kitty-dropdown-tray"
        echo "warning: could not build the native X11 tray helper." >&2
        echo "         Install the X11 development headers (libx11) and retry." >&2
    fi
else
    echo "warning: no C compiler found; the native X11 tray helper was not built." >&2
    echo "         The hotkey still works without it." >&2
fi

if [[ $lib_only -eq 1 ]]; then
    echo "installed:"
    echo "  $lib_dir/kitty_dropdown"
    if [[ $tray_built -eq 1 ]]; then
        echo "  $bin_dir/kitty-dropdown-tray"
    fi
    echo "launchers left untouched (--lib-only)."
else
    backup_regular_file "$scripts_dir/kitty-dropdown"
    backup_regular_file "$bin_dir/kitty-dropdown"

    # Replace symlinks atomically instead of writing through them; the dotfiles
    # package may point the launcher at a checkout.
    write_launcher "$bin_dir/kitty-dropdown"
    write_wrapper "$scripts_dir/kitty-dropdown"

    echo "installed:"
    echo "  $lib_dir/kitty_dropdown"
    echo "  $scripts_dir/kitty-dropdown"
    echo "  $bin_dir/kitty-dropdown"
    if [[ $tray_built -eq 1 ]]; then
        echo "  $bin_dir/kitty-dropdown-tray"
    fi
fi

if [[ $enable_systemd -eq 1 ]]; then
    mkdir -p "$unit_dir"
    ln -sfn "$root/systemd/kitty-dropdown.service" \
        "$unit_dir/kitty-dropdown.service"
    systemctl --user daemon-reload
    systemctl --user enable --now kitty-dropdown.service
    echo "  $unit_dir/kitty-dropdown.service -> $root/systemd/kitty-dropdown.service"
    echo "enabled kitty-dropdown.service"
else
    if [[ -L $unit_dir/kitty-dropdown.service ]]; then
        echo "note: an existing systemd unit is installed:" >&2
        echo "  $unit_dir/kitty-dropdown.service" >&2
        echo "To switch to niri autostart, run:" >&2
        echo "  systemctl --user disable --now kitty-dropdown.service" >&2
        echo "  rm -f $unit_dir/kitty-dropdown.service" >&2
        echo "  systemctl --user daemon-reload" >&2
    fi
    echo "systemd unit not installed (use --systemd if you want it)."
fi

if ! command -v kitty >/dev/null 2>&1; then
    echo "warning: kitty not found in PATH" >&2
fi
if ! command -v niri >/dev/null 2>&1; then
    echo "note: niri not found in PATH; the niri backend will be unavailable." >&2
fi
if ! python3 -c 'import PySide6' >/dev/null 2>&1; then
    echo "warning: PySide6 is not importable; the Qt tray (niri/Plasma/Sway)" >&2
    echo "         will not work. Install python-pyside6 (Arch) or PySide6." >&2
fi

if [[ $lib_only -eq 0 ]]; then
cat <<EOF

Next steps (niri example; the same command works in Plasma, i3 and Sway):
  - Add the tray to niri's autostart. If you use niri-autostart.sh with its
    start_bg helper:
      start_bg sh -c 'exec "\$HOME/.local/bin/kitty-dropdown" >/dev/null 2>&1'
    Or directly in config.kdl:
      spawn-at-startup "sh" "-c" "exec \$HOME/.local/bin/kitty-dropdown >/dev/null 2>&1"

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

  - Logs: \${XDG_STATE_HOME:-\$HOME/.local/state}/kitty-dropdown/
EOF
fi
