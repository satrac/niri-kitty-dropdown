# kitty-dropdown

A tray-aware dropdown terminal for [niri](https://github.com/niri-wm/niri),
KDE Plasma (KWin), [i3](https://i3wm.org/), Sway and
[kitty](https://sw.kovidgoyal.net/kitty/).

The project was formerly `niri-kitty-dropdown`; the i3/Sway implementation
from `i3-kitty-dropdown` has been merged into it.

The kitty process runs as a hidden single-instance server. Showing and hiding
uses kitty's own remote control (`resize-os-window`), so the window disappears
completely from the compositor's window list — no scratch workspace, no parked
window, and the shell state survives. Placement uses niri IPC on niri, KWin's
scripting API on Plasma, and i3 IPC (`i3-msg`/`swaymsg`) on i3 and Sway.

A StatusNotifierItem tray icon (shown by DMS, Quickshell, Waybar, Plasma, etc.)
is used on niri, Plasma and Sway. On i3, a small native X11/XEmbed tray helper
docks into i3bar without Qt, D-Bus or a StatusNotifierItem bridge.

```
SUPER+F12 / tray click  ->  show on the focused monitor (floating, 100% x 85%)
SUPER+F12 / tray click  ->  hide (kitty unmaps its own window)
```

## Why

Compositors have no portable hide-to-tray mechanism for a normal terminal.
Kitty can hide its own OS window via its remote-control protocol, which gives
a real hide-to-tray without compositor support.

## Requirements

- Linux, kitty (tested with kitty 0.51.1), and one of:
  - niri (tested with 26.04)
  - KDE Plasma 6 with KWin scripting
  - i3 4.20+ (tested with 4.25)
  - Sway (including SwayFX)
- Python 3.10+
- On Plasma: `python-dbus` and `python-gobject` for KWin's session D-Bus API
- On niri/Plasma/Sway: PySide6 for the Qt StatusNotifierItem tray
  (`python-pyside6` on Arch, `PySide6` via pip)
- On i3: a C compiler and X11 development headers for the native tray helper
  (`base-devel` + `libx11` on Arch, `build-essential` + `libx11-dev` on Debian),
  plus i3bar's tray. The helper is optional; the hotkey/CLI works without it.
- A StatusNotifierItem host on niri/Plasma/Sway: DMS/Quickshell/Plasma panel,
  or Waybar with the `tray` module. Without a tray host the CLI/hotkey still
  works.
- `kitty` remote control is enabled **for this instance only** via the
  per-instance `allow_remote_control=socket` option; no global config change is
  needed.

## Install

```sh
git clone git@github.com:satrac/kitty-dropdown.git
cd kitty-dropdown
./install.sh
```

`install.sh` installs:

- `~/.local/lib/kitty-dropdown/kitty_dropdown` — a self-contained copy of the
  Python package
- `~/.local/bin/kitty-dropdown` — a small local launcher
- `~/.config/niri/scripts/kitty-dropdown` — the niri hotkey wrapper
- `~/.local/bin/kitty-dropdown-tray` — the optional native X11/XEmbed tray
  helper for i3 (built when a C compiler and libX11 are available)

The launchers run `python3 -m kitty_dropdown` against the installed copy, so
they do not require the package to be pip-installed and do not reference the
checkout. The source tree may live on a network mount, be moved, or be removed
after installation; re-run `install.sh` to update the installed copy. The
source-tree wrappers in `bin/` run against the checkout directly and are only
useful while developing.

With `--lib-only`, the package copy under `~/.local/lib` and the native tray
helper are updated; the launchers are left alone. That suits setups that manage
the launchers with dotfiles/stow.

The tray is normally started by the session's autostart; no systemd unit is
installed by default. If you prefer a user unit, run `./install.sh --systemd`;
it links and enables the optional unit (only useful if your session reaches
`graphical-session.target`).

## niri configuration

The window itself is a normal floating kitty window. This window rule is
recommended:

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
Mod+F12 { spawn "/home/USER/.local/bin/kitty-dropdown" "--toggle"; }
```

Start the tray from `niri-autostart.sh` (or `config.kdl`):

```sh
start_bg sh -c 'exec "$HOME/.local/bin/kitty-dropdown" >/dev/null 2>&1'
```

## KDE Plasma configuration

The dotfiles `plasma` package provides the KWin shortcut and autostart
integration; the core command is the same:

```sh
kitty-dropdown --toggle
kitty-dropdown --tray
```

Plasma uses KWin's scripting API over the session D-Bus. The tray is a Qt
StatusNotifierItem hosted by the Plasma panel.

## i3 configuration

Add these lines to `~/.config/i3/config` (or an included file):

```i3config
# Start the native XEmbed tray icon. No Qt, D-Bus or snixembed is involved;
# i3bar hosts the icon directly.
exec --no-startup-id ~/.local/bin/kitty-dropdown --tray

# Toggle the dropdown.
bindsym $mod+F12 exec --no-startup-id ~/.local/bin/kitty-dropdown --toggle

# Float it as soon as it maps, so it never flashes as a tiled window.
for_window [class="^kitty-dropdown$"] floating enable, border pixel 2
```

Then reload i3:

```sh
i3-msg reload
```

The `for_window` rule is optional but recommended; the CLI also floats the
window before placing it. The i3 backend runs kitty on X11 so i3 can match its
`WM_CLASS` (`kitty-dropdown`).

## Sway configuration

```swayconfig
exec ~/.local/bin/kitty-dropdown --tray
bindsym $mod+F12 exec ~/.local/bin/kitty-dropdown --toggle
for_window [app_id="^kitty-dropdown$"] floating enable, border pixel 2
for_window [class="^kitty-dropdown$"] floating enable, border pixel 2
```

Sway uses native Wayland kitty and `swaymsg` IPC. The Qt tray is a
StatusNotifierItem hosted by Waybar's tray module. No Sway scratchpad or
separate tray script is needed.

## Usage

```sh
kitty-dropdown --toggle          # toggle (hotkey)
kitty-dropdown --show            # show, place, focus
kitty-dropdown --hide            # hide
kitty-dropdown --status          # visible | hidden | stopped
kitty-dropdown --close-terminal  # close the shell and the kitty server
kitty-dropdown --tray            # run the tray service
kitty-dropdown                   # same as --tray
```

Tray menu:

- **Toggle dropdown**
- **Close terminal** — closes the shell and the hidden kitty server
- **Quit tray** — hides the dropdown and stops the tray process; the hidden
  kitty server stays, so the next launch restores the same shell

Tray behavior depends on the session:

- **niri / Plasma / Sway:** Qt StatusNotifierItem tray
- **i3:** native X11/XEmbed helper hosted by i3bar; left/middle click toggles,
  right click opens a small `rofi`/`dmenu` menu

If the tray is not running, the hotkey starts it on demand. Set
`KITTY_DROPDOWN_NO_TRAY=1` for hotkey-only mode.

### Toggle behaviour

- Hidden / no terminal -> show on the focused workspace and focus it.
- Visible on the focused workspace, focused -> hide.
- Visible on the focused workspace but behind another window -> focus it.
- Visible on another workspace -> move it to the focused workspace and focus it.

### Layout memory

The dropdown always returns floating on the focused workspace. This tray
variant intentionally does not remember a manually tiled state.

## How it works

1. The CLI checks whether a `kitty-dropdown` window is mapped in the active
   compositor and whether the hidden kitty server has a terminal.
2. On show, it starts this hidden kitty server if needed:

   ```sh
   kitty --single-instance --instance-group kitty-dropdown \
         --class kitty-dropdown --start-as=hidden \
         -o allow_remote_control=socket \
         --listen-on unix:$XDG_RUNTIME_DIR/kitty-dropdown.sock
   ```

3. It creates a terminal with `kitty @ launch --type=os-window`, shows the OS
   window with `kitty @ resize-os-window --action=show --match all`, and then
   places it:
   - **niri:** niri IPC — float on the focused workspace, 100% x 85%, focus.
   - **Plasma:** KWin scripting over D-Bus — active screen, top edge, full
     width, 85% tall, skip taskbar/pager, keep above, focus.
   - **i3 / Sway:** i3 IPC (`i3-msg` / `swaymsg`) — float on the focused
     workspace, top/bottom edge, full width, 85% tall, then focus.
4. On hide, `kitty @ resize-os-window --action=hide --match all` unmaps the
   window. The kitty process and shell keep running.
5. The tray updates its status icon from the same window/terminal checks:
   - Qt SNI tray polls once per second on niri/Plasma/Sway.
   - The native i3 helper reads the X11 window tree directly and does not need
     a Python process between clicks.

Logs: `~/.local/state/kitty-dropdown/tray.log` and `kitty.log` (written by the
CLI). The native i3 tray helper writes errors to stderr/the i3 session log.

## Environment

- `KITTY_DROPDOWN_PERCENT` — height percentage (default `85`, clamped 10–100)
- `KITTY_DROPDOWN_POSITION` — `top` or `bottom` for i3/Sway (default `top`)
- `KITTY_DROPDOWN_BORDER` — i3/Sway border width in pixels (default `2`; `0`
  disables)
- `KITTY_DROPDOWN_MARGIN` — i3/Sway inset from the workspace edges in pixels
  (default `0`)
- `KITTY_DROPDOWN_BACKEND` — force `niri`, `plasma`/`kwin`, `i3` or `sway`;
  normally auto-detected from `NIRI_SOCKET`, `SWAYSOCK`, `I3SOCK` and
  `XDG_CURRENT_DESKTOP`
- `KITTY_DROPDOWN_NO_TRAY` — set to a non-empty value to skip the tray
  (hotkey-only)
- `KITTY_DROPDOWN_TRAY_BIN` — explicit path to the native i3 tray helper
- `KITTY_DROPDOWN_CLI` — path the native tray helper should execute (normally
  derived from its own location)

The old `I3_KITTY_DROPDOWN_*` environment variable names are still accepted as
fallbacks for `PERCENT`, `POSITION`, `BORDER`, `MARGIN`, `NO_TRAY`,
`TRAY_BIN` and `CLI`.

## Uninstall

```sh
# only if you used the optional systemd unit:
systemctl --user disable --now kitty-dropdown.service
rm -f ~/.config/systemd/user/kitty-dropdown.service
systemctl --user daemon-reload

rm -f ~/.local/bin/kitty-dropdown \
      ~/.local/bin/kitty-dropdown-tray \
      ~/.config/niri/scripts/kitty-dropdown
rm -rf ~/.local/lib/kitty-dropdown
```

Remove the tray/hotkey lines from your compositor config, then reload it.

## Caveats

- Hiding is a kitty feature; other terminals are not supported.
- i3 uses X11 kitty (`WM_CLASS=kitty-dropdown`), so it requires a normal X11
  i3 session. Sway uses native Wayland kitty.
- The i3 tray icon requires i3bar's XEmbed tray; the Qt SNI tray on
  niri/Plasma/Sway requires a StatusNotifierItem host.
- The tray menu on i3 needs `rofi` or `dmenu`; without either, right-click
  toggles.
- The current kitty window gets a new container id each time it is shown; the
  app always re-discovers it by its `kitty-dropdown` class/app-id.
- If the compositor restarts, the hidden kitty server may survive or be
  killed depending on the compositor; the next toggle starts a fresh one if
  needed.

## License

MIT. See [LICENSE](LICENSE).
