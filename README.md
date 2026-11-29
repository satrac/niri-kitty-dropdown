# niri-kitty-dropdown

A tray-aware dropdown terminal for [niri](https://github.com/niri-wm/niri) and
[kitty](https://sw.kovidgoyal.net/kitty/).

The kitty process runs as a hidden single-instance server. Showing and hiding
uses kitty's own remote control (`resize-os-window`), so the window disappears
completely from niri's window list — no scratch workspace, no parked window, and
the shell state survives. A StatusNotifierItem tray icon (shown by DMS,
Quickshell, Waybar, etc.) toggles the dropdown and exposes a small menu.

```
SUPER+F12 / tray click  ->  show on the focused monitor (floating, 100% x 85%)
SUPER+F12 / tray click  ->  hide (kitty unmaps its own window)
```

## Why

niri has no hidden workspaces or minimize action, so a scratch window normally
has to be parked on an inactive workspace. Kitty can hide its own OS window via
its remote-control protocol, which gives a real hide-to-tray without any
compositor support.

## Requirements

- Linux, niri, kitty (tested with niri 26.04 and kitty 0.51.1)
- Python 3.10+
- PySide6 for the tray (`python-pyside6` on Arch, `PySide6` via pip)
- A StatusNotifierItem host: DMS/Quickshell, Waybar with the `tray` module, etc.
  Without a tray host the CLI/hotkey still works.
- `kitty` remote control is enabled **for this instance only** via the
  per-instance `allow_remote_control=socket` option; no global config change is
  needed.

## Install

```sh
git clone https://github.com/satrac/niri-kitty-dropdown.git
cd niri-kitty-dropdown
./install.sh
```

`install.sh` installs:

- `~/.local/lib/niri-kitty-dropdown/niri_kitty_dropdown` — a self-contained
  copy of the Python package
- `~/.local/bin/niri-kitty-dropdown` — a small local launcher
- `~/.config/niri/scripts/kitty-dropdown` — the hotkey wrapper

The launchers run `python3 -m niri_kitty_dropdown` against the installed copy,
so they do not require the package to be pip-installed and do not reference the
checkout. The source tree may live on a network mount, be moved, or be removed
after installation; re-run `install.sh` to update the installed copy. The
source-tree wrappers in `bin/` run against the checkout directly and are only
useful while developing.

With `--lib-only`, only the package copy under `~/.local/lib` is updated; the
launchers are left alone. That suits setups that manage the launchers with
dotfiles/stow.

The tray is normally started by niri's autostart; no systemd unit is installed
by default. The installer prints the line to add to your autostart (see
[Starting at login](#starting-at-login)). If you prefer a user unit, run
`./install.sh --systemd`; it links and enables the optional unit (only useful
if your niri session reaches `graphical-session.target`).

The installer backs up an existing regular
`~/.config/niri/scripts/kitty-dropdown` before replacing it with the hotkey
wrapper.

### Starting at login

Add this to `~/.config/niri/scripts/niri-autostart.sh` (the snippet assumes the
`start_bg` helper used by that script):

```sh
start_bg sh -c 'exec "$HOME/.local/bin/niri-kitty-dropdown" >/dev/null 2>&1'
```

Or directly in `config.kdl`:

```kdl
spawn-at-startup "sh" "-c" "exec $HOME/.local/bin/niri-kitty-dropdown >/dev/null 2>&1"
```

The tray lock makes this idempotent. The hotkey also starts the tray on demand
if it is not already running.

## niri configuration

The window itself is a normal floating kitty window. This window rule is
recommended (the existing DMS/kitty-dropdown rule is equivalent):

```kdl
window-rule {
    match app-id=r#"^kitty-dropdown$"#
    open-floating true
    default-floating-position x=0 y=0 relative-to="top"
    default-column-width { proportion 1.0; }
    default-window-height { proportion 0.85; }
}
```

Keep your existing hotkey bind. The wrapper defaults to `--toggle`:

```kdl
Mod+F12 hotkey-overlay-title="Dropdown Terminal" {
    spawn "/home/USER/.config/niri/scripts/kitty-dropdown";
}
```

Or call the installed command directly:

```kdl
Mod+F12 { spawn "/home/USER/.local/bin/niri-kitty-dropdown" "--toggle"; }
```

## Usage

```sh
niri-kitty-dropdown --toggle          # toggle (hotkey)
niri-kitty-dropdown --show            # show, place, focus
niri-kitty-dropdown --hide            # hide
niri-kitty-dropdown --status          # visible | hidden | stopped
niri-kitty-dropdown --close-terminal  # close the shell and the kitty server
niri-kitty-dropdown                   # run the tray service
```

Tray menu:

- **Toggle dropdown**
- **Close terminal** — closes the shell and the hidden kitty server
- **Quit tray** — hides the dropdown and stops the tray process; the hidden
  kitty server stays, so the next launch restores the same shell

The tray service is started by niri's autostart at login (or by the optional
systemd unit). If it is not running, the hotkey starts it automatically after
the first toggle.

Left-click or middle-click the tray icon to toggle. The icon shows a green dot
when the dropdown is visible, gray when hidden, and amber when no terminal is
running.

### Layout memory

The dropdown always returns floating on the focused workspace. This tray
variant intentionally does not remember a manually tiled state; that belongs to
workspace-parking variants.

## How it works

1. The tray service checks whether a `kitty-dropdown` window is mapped in niri.
2. On show, it starts this hidden kitty server if needed:

   ```sh
   kitty --single-instance --instance-group niri-kitty-dropdown \
         --class kitty-dropdown --start-as=hidden \
         -o allow_remote_control=socket \
         --listen-on unix:$XDG_RUNTIME_DIR/niri-kitty-dropdown.sock
   ```

3. It creates a terminal with `kitty @ launch --type=os-window`, shows the OS
   window with `kitty @ resize-os-window --action=show --match all`, and then
   uses niri IPC to move it to the focused workspace, float it, size it to
   100% x 85%, and focus it.
4. On hide, `kitty @ resize-os-window --action=hide --match all` unmaps the
   window. The kitty process and shell keep running.
5. A one-second poll updates the tray icon and tooltip.

Logs: `~/.local/state/niri-kitty-dropdown/tray.log` and `kitty.log`.

## Environment

- `KITTY_DROPDOWN_PERCENT` — height percentage (default `85`, clamped 10–100)

## Uninstall

```sh
# only if you used the optional systemd unit:
systemctl --user disable --now niri-kitty-dropdown.service
rm -f ~/.config/systemd/user/niri-kitty-dropdown.service
systemctl --user daemon-reload

rm -f ~/.local/bin/niri-kitty-dropdown \
      ~/.config/niri/scripts/kitty-dropdown
rm -rf ~/.local/lib/niri-kitty-dropdown
```

Remove the tray line from `~/.config/niri/scripts/niri-autostart.sh` (or the
`spawn-at-startup` entry in `config.kdl`), then reload niri.

## Caveats

- Hiding is a kitty feature; other terminals are not supported.
- niri restarts (or a Wayland compositor restart) kill the kitty server; the
  next toggle starts a fresh one.
- The tray icon requires a StatusNotifierItem host. The CLI/hotkey does not.
- Placement is niri-specific; on other compositors the window still toggles but
  the show path's placement actions will fail.
- The current kitty window gets a new niri window id each time it is shown;
  the app always re-discovers it by `app-id`.

## License

MIT. See [LICENSE](LICENSE).
