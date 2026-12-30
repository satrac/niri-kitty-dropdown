"""Core logic for kitty-dropdown.

This module intentionally has no Qt imports, so the CLI can toggle the
dropdown without starting a graphical toolkit.
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, TypeAlias, cast

APP_ID = "kitty-dropdown"
INSTANCE_GROUP = "kitty-dropdown"
DEFAULT_PERCENT = 85
DEFAULT_POSITION = "top"
DEFAULT_BORDER = 2
DEFAULT_MARGIN = 0
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
STATE_DIR = Path(
    os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))
) / "kitty-dropdown"
SOCKET = RUNTIME_DIR / "kitty-dropdown.sock"
TOGGLE_LOCK = RUNTIME_DIR / "kitty-dropdown-toggle.lock"
TRAY_LOCK = RUNTIME_DIR / "kitty-dropdown-tray.lock"
LOG_FILE = STATE_DIR / "tray.log"
KITTY_LOG = STATE_DIR / "kitty.log"

JsonValue: TypeAlias = (
    bool
    | int
    | float
    | str
    | Sequence["JsonValue"]
    | Mapping[str, "JsonValue"]
    | None
)


def clamp_percent(value: str | int | None, default: int = DEFAULT_PERCENT) -> int:
    """Clamp the dropdown height percentage to a sane range."""
    try:
        number = int(value) if value is not None else default
    except (TypeError, ValueError):
        number = default
    return max(10, min(100, number))


def normalize_position(value: str | None, default: str = DEFAULT_POSITION) -> str:
    """Return the dropdown edge: ``top`` or ``bottom``."""
    candidate = (value or "").strip().lower()
    return candidate if candidate in ("top", "bottom") else default


def env_int(
    name: str,
    default: int,
    *,
    minimum: int = 0,
    maximum: int = 1000,
) -> int:
    raw = os.environ.get(name)
    try:
        value = int(raw) if raw is not None and raw != "" else default
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _env_int_any(
    names: Sequence[str],
    default: int,
    *,
    minimum: int = 0,
    maximum: int = 1000,
) -> int:
    for name in names:
        if os.environ.get(name) not in (None, ""):
            return env_int(name, default, minimum=minimum, maximum=maximum)
    return max(minimum, min(maximum, default))


PERCENT = clamp_percent(
    os.environ.get("KITTY_DROPDOWN_PERCENT")
    or os.environ.get("I3_KITTY_DROPDOWN_PERCENT")
)
POSITION = normalize_position(
    os.environ.get("KITTY_DROPDOWN_POSITION")
    or os.environ.get("I3_KITTY_DROPDOWN_POSITION")
)
BORDER = _env_int_any(
    ("KITTY_DROPDOWN_BORDER", "I3_KITTY_DROPDOWN_BORDER"),
    DEFAULT_BORDER,
    maximum=20,
)
MARGIN = _env_int_any(
    ("KITTY_DROPDOWN_MARGIN", "I3_KITTY_DROPDOWN_MARGIN"),
    DEFAULT_MARGIN,
    maximum=500,
)


def log(message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"
    try:
        print(line, file=sys.stderr, flush=True)
    except OSError:
        pass
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            _ = handle.write(line + "\n")
    except OSError:
        pass


def _run(
    argv: list[str],
    *,
    timeout: float = 3.0,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=env,
    )


def _x11_env() -> dict[str, str]:
    """Force X11 for kitty when using the i3 backend."""
    env = dict(os.environ)
    env.pop("WAYLAND_DISPLAY", None)
    return env


def _detail(proc: subprocess.CompletedProcess[str]) -> str:
    return proc.stderr.strip() or proc.stdout.strip() or "unknown error"


def niri_json(*args: str) -> JsonValue:
    proc = _run(["niri", "msg", "--json", *args])
    if proc.returncode != 0:
        raise RuntimeError(f"niri msg --json {' '.join(args)}: {_detail(proc)}")
    try:
        return cast(JsonValue, json.loads(proc.stdout or "null"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"invalid JSON from niri msg --json {' '.join(args)}: {exc}"
        ) from exc


def niri_action(*args: str) -> None:
    proc = _run(["niri", "msg", "action", *args])
    if proc.returncode != 0:
        raise RuntimeError(f"niri action {' '.join(args)}: {_detail(proc)}")


def kitty_remote(*args: str, timeout: float = 3.0) -> subprocess.CompletedProcess[str]:
    env = _x11_env() if _session() == "i3" else None
    return _run(
        ["kitty", "@", "--to", f"unix:{SOCKET}", *args],
        timeout=timeout,
        env=env,
    )


def server_alive() -> bool:
    if not SOCKET.exists():
        return False
    try:
        return kitty_remote("ls", timeout=1.0).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def kitty_ls() -> JsonValue | None:
    try:
        proc = kitty_remote("ls", timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        return cast(JsonValue, json.loads(proc.stdout))
    except json.JSONDecodeError:
        return None


def has_terminal(data: JsonValue) -> bool:
    """Return True if kitty's JSON listing contains a terminal window."""
    if not isinstance(data, list):
        return False
    for os_window in data:
        if not isinstance(os_window, dict):
            continue
        tabs = os_window.get("tabs")
        if not isinstance(tabs, list):
            continue
        for tab in tabs:
            if isinstance(tab, dict) and tab.get("windows"):
                return True
    return False


def _kitty_log_tail(lines: int = 15) -> str:
    try:
        content = KITTY_LOG.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


def ensure_server() -> None:
    """Start the hidden kitty server if it is not already running."""
    if server_alive():
        return

    if SOCKET.exists():
        try:
            SOCKET.unlink()
        except OSError as exc:
            log(f"could not remove stale kitty socket {SOCKET}: {exc}")

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    x11 = _session() == "i3"
    command = [
        "kitty",
        "--single-instance",
        "--instance-group",
        INSTANCE_GROUP,
        "--class",
        APP_ID,
    ]
    if x11:
        command += ["--name", APP_ID]
    command += [
        "--start-as=hidden",
        "-o",
        "allow_remote_control=socket",
        "--listen-on",
        f"unix:{SOCKET}",
    ]
    log("starting hidden kitty server")
    try:
        with KITTY_LOG.open("ab") as kitty_log:
            _ = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=kitty_log,
                stderr=kitty_log,
                start_new_session=True,
                close_fds=True,
                env=_x11_env() if x11 else None,
            )
    except OSError as exc:
        raise RuntimeError(f"could not start kitty: {exc}") from exc

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if server_alive():
            return
        time.sleep(0.1)

    tail = _kitty_log_tail()
    detail = f"; kitty log tail:\n{tail}" if tail else ""
    raise RuntimeError(f"kitty server did not start within 5s{detail}")


def _spawn_kitty_client() -> None:
    """Create a window in the existing hidden kitty instance."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    x11 = _session() == "i3"
    command = [
        "kitty",
        "--single-instance",
        "--instance-group",
        INSTANCE_GROUP,
        "--class",
        APP_ID,
    ]
    if x11:
        command += ["--name", APP_ID]
    with KITTY_LOG.open("ab") as kitty_log:
        _ = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=kitty_log,
            stderr=kitty_log,
            start_new_session=True,
            close_fds=True,
            env=_x11_env() if x11 else None,
        )


def ensure_window() -> None:
    """Make sure at least one terminal window exists in the kitty server."""
    if has_terminal(kitty_ls()):
        return

    log("creating kitty window")
    proc = kitty_remote("launch", "--type=os-window", timeout=5.0)
    if proc.returncode != 0:
        log(f"kitty launch failed ({_detail(proc)}); trying a kitty client")
        _spawn_kitty_client()

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if has_terminal(kitty_ls()):
            return
        time.sleep(0.1)
    raise RuntimeError("kitty window did not appear")


def _niri_focused_workspace() -> dict[str, JsonValue]:
    workspaces = niri_json("workspaces")
    if not isinstance(workspaces, list):
        raise RuntimeError("invalid workspaces response from niri")
    for workspace in workspaces:
        if isinstance(workspace, dict) and workspace.get("is_focused"):
            return workspace
    raise RuntimeError("no focused niri workspace")


def _niri_focused_output_name() -> str:
    data = niri_json("focused-output")
    name = data.get("name") if isinstance(data, dict) else None
    if not name:
        raise RuntimeError("cannot determine focused niri output")
    return str(name)


def _session() -> str:
    """Return the active session backend: niri, plasma, sway or i3."""
    override = os.environ.get("KITTY_DROPDOWN_BACKEND", "").strip().lower()
    if override in ("plasma", "kwin"):
        return "plasma"
    if override in ("niri", "i3", "sway"):
        return override
    if os.environ.get("NIRI_SOCKET"):
        return "niri"
    desktop = os.environ.get("XDG_CURRENT_DESKTOP") or ""
    parts = {
        part.strip().lower()
        for part in desktop.replace(";", ":").split(":")
        if part.strip()
    }
    # niri exports XDG_CURRENT_DESKTOP=niri:KDE:gnome for Qt theming.
    if "niri" in parts:
        return "niri"
    if "sway" in parts or os.environ.get("SWAYSOCK"):
        return "sway"
    if "i3" in parts or os.environ.get("I3SOCK"):
        return "i3"
    if parts & {"kde", "plasma"}:
        return "plasma"
    if os.environ.get("KDE_FULL_SESSION", "").lower() == "true" or bool(
        os.environ.get("KDE_SESSION_VERSION")
    ):
        return "plasma"
    return "niri"


def _is_plasma() -> bool:
    """Return True when running under KDE Plasma/KWin."""
    return _session() == "plasma"


def _tray_disabled() -> bool:
    return bool(
        os.environ.get("KITTY_DROPDOWN_NO_TRAY")
        or os.environ.get("I3_KITTY_DROPDOWN_NO_TRAY")
    )


def _kwin_eval(expression: str, *, timeout: float = 3.0) -> JsonValue:
    """Evaluate a JavaScript expression in KWin's scripting engine.

    KWin scripts cannot write to stdout, so the script sends its JSON result
    back through callDBus() to a short-lived private D-Bus service owned by
    this process.
    """
    try:
        import dbus  # type: ignore[import-untyped]
        import dbus.bus  # type: ignore[import-untyped]
        import dbus.service  # type: ignore[import-untyped]
        import dbus.mainloop.glib  # type: ignore[import-untyped]
        from gi.repository import GLib  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError(
            "Plasma backend requires python-dbus and python-gobject"
        ) from exc

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)

    suffix = f"{os.getpid()}-{time.monotonic_ns()}"
    service_name = f"com.johnm.KittyDropdown.p{os.getpid()}.t{time.monotonic_ns()}"
    script_name = f"kitty-dropdown-{suffix}"

    class Receiver(dbus.service.Object):  # type: ignore[misc]
        def __init__(self) -> None:
            super().__init__(bus, "/")
            self.payload: str | None = None
            self.loop: Any = None

        @dbus.service.method(  # type: ignore[misc]
            "com.johnm.KittyDropdown", in_signature="s", out_signature=""
        )
        def result(self, payload: object) -> None:
            self.payload = str(payload)
            if self.loop is not None:
                self.loop.quit()

    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    bus = dbus.bus.BusConnection(address) if address else dbus.SessionBus(private=True)
    scripting: Any = None
    script_id: int | None = None
    script_path = ""
    bus_name: Any = None
    try:
        receiver = Receiver()
        bus_name = dbus.service.BusName(service_name, bus, do_not_queue=True)
        scripting = dbus.Interface(
            bus.get_object("org.kde.KWin", "/Scripting"),
            "org.kde.kwin.Scripting",
        )
        with tempfile.NamedTemporaryFile(
            "w",
            suffix=".js",
            prefix="kitty-dropdown-",
            delete=False,
            encoding="utf-8",
        ) as handle:
            script_path = handle.name
            _ = handle.write(
                f'callDBus({json.dumps(service_name)}, "/", '
                f'"com.johnm.KittyDropdown", "result", '
                f"String({expression}));\n"
            )
        script_id = int(scripting.loadScript(script_path, script_name, signature="ss"))
        script = dbus.Interface(
            bus.get_object("org.kde.KWin", f"/Scripting/Script{script_id}"),
            "org.kde.kwin.Script",
        )
        script.run(signature="")

        timed_out = False

        def on_timeout() -> bool:
            nonlocal timed_out
            timed_out = True
            if receiver.loop is not None:
                receiver.loop.quit()
            return False

        if receiver.payload is None:
            receiver.loop = GLib.MainLoop()
            timer_id = GLib.timeout_add(int(timeout * 1000), on_timeout)
            receiver.loop.run()
            if not timed_out:
                try:
                    GLib.source_remove(timer_id)
                except Exception:
                    pass

        if receiver.payload is None:
            raise RuntimeError("KWin scripting request timed out")
        try:
            return cast(JsonValue, json.loads(receiver.payload))
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"invalid JSON from KWin script: {receiver.payload!r}"
            ) from exc
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"KWin scripting failed: {exc}") from exc
    finally:
        if scripting is not None and script_id is not None:
            try:
                scripting.unloadScript(script_name, signature="s")
            except Exception:
                pass
        if script_path:
            try:
                os.unlink(script_path)
            except OSError:
                pass
        # Release the BusName while the connection is still open, otherwise
        # its __del__ calls release_name() on a closed connection.
        bus_name = None
        try:
            bus.close()
        except Exception:
            pass


def _kwin_find_window() -> dict[str, JsonValue] | None:
    js = """
(function () {
    var appId = __APP_ID__;
    var windows = workspace.windowList();
    for (var i = 0; i < windows.length; i++) {
        var w = windows[i];
        if (String(w.resourceClass || "") !== appId) { continue; }
        var onCurrent = !!w.onAllDesktops;
        var desktops = w.desktops || [];
        for (var j = 0; j < desktops.length; j++) {
            if (String(desktops[j].id) === String(workspace.currentDesktop.id)) {
                onCurrent = true;
            }
        }
        return JSON.stringify({
            id: String(w.internalId),
            active: !!w.active,
            minimized: !!w.minimized,
            caption: String(w.caption || ""),
            on_current_desktop: onCurrent
        });
    }
    return JSON.stringify(null);
})()
""".replace("__APP_ID__", json.dumps(APP_ID))
    result = _kwin_eval(js)
    if isinstance(result, dict):
        return cast(dict[str, JsonValue], result)
    return None


def _kwin_place_window(window: dict[str, JsonValue]) -> None:
    raw_window_id = window.get("id")
    if not isinstance(raw_window_id, str) or not raw_window_id:
        raise RuntimeError("dropdown window has no id")
    window_id = raw_window_id
    js = """
(function () {
    var id = __WINDOW_ID__;
    var windows = workspace.windowList();
    for (var i = 0; i < windows.length; i++) {
        var w = windows[i];
        if (String(w.internalId) !== id) { continue; }
        w.onAllDesktops = false;
        w.desktops = [workspace.currentDesktop];
        w.minimized = false;
        w.setMaximize(false, false);
        w.fullScreen = false;
        w.noBorder = true;
        w.skipTaskbar = true;
        w.skipPager = true;
        w.keepAbove = true;
        var screen = workspace.activeScreen;
        workspace.sendClientToScreen(w, screen);
        var area = screen.geometry;
        var height = Math.round(area.height * __PERCENT__ / 100);
        w.frameGeometry = {
            x: area.x,
            y: area.y,
            width: area.width,
            height: height
        };
        workspace.activeWindow = w;
        workspace.raiseWindow(w);
        return JSON.stringify({ok: true, screen: String(screen.name)});
    }
    return JSON.stringify({ok: false});
})()
"""
    js = js.replace("__WINDOW_ID__", json.dumps(window_id)).replace(
        "__PERCENT__", str(PERCENT)
    )
    result = _kwin_eval(js)
    if not isinstance(result, dict) or not result.get("ok"):
        raise RuntimeError(
            f"dropdown window {window_id} disappeared before it could be placed"
        )
    screen = result.get("screen") or "active screen"
    log(f"placed dropdown window {window_id} on {screen}")


def _niri_find_window() -> dict[str, JsonValue] | None:
    windows = niri_json("windows")
    if not isinstance(windows, list):
        return None
    matches: list[dict[str, JsonValue]] = []
    for window in windows:
        if isinstance(window, dict) and str(window.get("app_id") or "") == APP_ID:
            matches.append(window)
    if not matches:
        return None
    for window in matches:
        if window.get("is_focused"):
            return window
    return matches[0]


def find_window() -> dict[str, JsonValue] | None:
    session = _session()
    if session == "plasma":
        return _kwin_find_window()
    if session in ("i3", "sway"):
        return _wm_find_window()
    return _niri_find_window()


def wait_for_window(timeout: float = 3.0) -> dict[str, JsonValue]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        window = find_window()
        if window:
            return window
        time.sleep(0.1)
    raise RuntimeError("dropdown window did not appear")


def _nudge_to_left_edge(window_id: int) -> None:
    """Full-width floating windows can end up offset; move them back to x=0."""
    try:
        windows = niri_json("windows")
    except Exception as exc:
        log(f"could not query window position: {exc}")
        return
    if not isinstance(windows, list):
        return
    window: dict[str, JsonValue] | None = None
    for item in windows:
        if isinstance(item, dict) and item.get("id") == window_id:
            window = item
            break
    if window is None:
        return
    raw_layout = window.get("layout")
    layout: dict[str, JsonValue] = raw_layout if isinstance(raw_layout, dict) else {}
    raw_position = layout.get("tile_pos_in_workspace_view")
    if isinstance(raw_position, list) and raw_position:
        raw_x = raw_position[0]
    else:
        raw_x = 0
    if not isinstance(raw_x, (int, float, str)):
        return
    try:
        x = int(round(float(raw_x)))
    except (TypeError, ValueError):
        return
    if x:
        niri_action(
            "move-floating-window", "--id", str(window_id), "-x", str(-x)
        )


def _niri_place_window(window: dict[str, JsonValue]) -> None:
    raw_window_id = window.get("id")
    if not isinstance(raw_window_id, int):
        raise RuntimeError("dropdown window has no id")
    window_id = str(raw_window_id)
    workspace = _niri_focused_workspace()
    output = _niri_focused_output_name()

    niri_action("move-window-to-monitor", "--id", window_id, output)
    niri_action(
        "move-window-to-workspace",
        "--window-id",
        window_id,
        str(workspace["idx"]),
        "--focus=false",
    )
    niri_action("move-window-to-floating", "--id", window_id)
    niri_action("set-window-width", "--id", window_id, "100%")
    niri_action("set-window-height", "--id", window_id, f"{PERCENT}%")
    _nudge_to_left_edge(raw_window_id)
    niri_action("focus-window", "--id", window_id)
    log(
        f"placed dropdown window {window_id} on {output} workspace {workspace['idx']}"
    )


def _wm_command_name() -> str:
    return "swaymsg" if _session() == "sway" else "i3-msg"


def _wm_json(*args: str) -> Any:
    """Run ``i3-msg -t`` or ``swaymsg -t`` and return decoded JSON."""
    command = _wm_command_name()
    proc = _run([command, "-t", *args])
    if proc.returncode != 0:
        raise RuntimeError(f"{command} -t {' '.join(args)}: {_detail(proc)}")
    try:
        return json.loads(proc.stdout or "null")
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"invalid JSON from {command} -t {' '.join(args)}: {exc}"
        ) from exc


def _wm_command(command: str) -> None:
    """Run one i3/Sway IPC command and raise if it reports failure."""
    wm = _wm_command_name()
    proc = _run([wm, command])
    if proc.returncode != 0:
        raise RuntimeError(f"{wm} {command!r}: {_detail(proc)}")
    try:
        replies = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return
    if not isinstance(replies, list):
        replies = [replies]
    for reply in replies:
        if isinstance(reply, dict) and reply.get("success") is False:
            raise RuntimeError(
                f"{wm} command failed: {command}: "
                f"{reply.get('error') or 'unknown error'}"
            )


def _wm_require() -> None:
    """Fail before starting kitty if i3/Sway IPC is not reachable."""
    wm = "Sway" if _session() == "sway" else "i3"
    try:
        _ = _wm_json("get_version")
    except Exception as exc:
        raise RuntimeError(
            f"{wm} is not reachable (is {wm.lower()} running?): {exc}"
        ) from exc


def _wm_iter_tree(
    node: dict[str, Any],
    workspace: dict[str, Any] | None = None,
    output: dict[str, Any] | None = None,
) -> Iterator[
    tuple[
        dict[str, Any],
        dict[str, Any] | None,
        dict[str, Any] | None,
    ]
]:
    """Walk an i3/Sway tree, including floating nodes."""
    node_type = node.get("type")
    if node_type == "workspace":
        workspace = node
    elif node_type == "output":
        output = node

    yield node, workspace, output

    for key in ("nodes", "floating_nodes"):
        for child in node.get(key) or []:
            if isinstance(child, dict):
                yield from _wm_iter_tree(child, workspace, output)


def window_matches(node: dict[str, Any]) -> bool:
    # Wayland Sway nodes have app_id with window=None; X11/i3 nodes have the
    # X11 window id with window_properties.
    if not node.get("window") and not node.get("app_id"):
        return False
    props = node.get("window_properties") or {}
    return (
        props.get("class") == APP_ID
        or props.get("instance") == APP_ID
        or node.get("app_id") == APP_ID
    )


def find_window_in_tree(tree: Any) -> dict[str, Any] | None:
    """Return the first dropdown window found in an i3/Sway get_tree reply."""
    if not isinstance(tree, dict):
        return None
    for node, workspace, output in _wm_iter_tree(tree):
        if window_matches(node):
            return {"node": node, "workspace": workspace, "output": output}
    return None


def _wm_find_window() -> dict[str, JsonValue] | None:
    info = find_window_in_tree(_wm_json("get_tree"))
    if isinstance(info, dict):
        return cast(dict[str, JsonValue], info)
    return None


def _wm_focused_workspace() -> dict[str, Any]:
    workspaces = _wm_json("get_workspaces")
    if isinstance(workspaces, list):
        for workspace in workspaces:
            if isinstance(workspace, dict) and workspace.get("focused"):
                return workspace
    wm = "Sway" if _session() == "sway" else "i3"
    raise RuntimeError(f"no focused {wm} workspace")


def _rect_nonempty(rect: Any) -> bool:
    if not isinstance(rect, dict):
        return False
    try:
        return int(rect.get("width") or 0) > 0 and int(rect.get("height") or 0) > 0
    except (TypeError, ValueError):
        return False


def _wm_focused_output_rect() -> dict[str, Any] | None:
    outputs = _wm_json("get_outputs")
    if not isinstance(outputs, list):
        return None
    for output in outputs:
        if isinstance(output, dict) and output.get("focused"):
            rect = output.get("rect")
            if _rect_nonempty(rect):
                return cast(dict[str, Any], rect)
    return None


def _wm_geometry_rect(workspace: dict[str, Any]) -> dict[str, Any]:
    if _session() == "sway":
        rect = _wm_focused_output_rect()
        if rect is not None:
            return rect
    rect = workspace.get("rect")
    if _rect_nonempty(rect):
        return cast(dict[str, Any], rect)
    rect = _wm_focused_output_rect()
    return rect if rect is not None else {}


def compute_geometry(
    rect: dict[str, Any],
    percent: int = PERCENT,
    position: str = POSITION,
    margin: int = MARGIN,
) -> tuple[int, int, int, int]:
    """Return ``(x, y, width, height)`` in global pixels for a workspace rect."""
    x = int(rect.get("x") or 0) + margin
    y = int(rect.get("y") or 0) + margin
    width = max(1, int(rect.get("width") or 0) - 2 * margin)
    available = max(1, int(rect.get("height") or 0) - 2 * margin)
    height = max(1, min(available, int(round(available * percent / 100))))
    if position == "bottom":
        y += available - height
    return x, y, width, height


def quote_i3(value: str) -> str:
    """Quote a workspace name for the i3/Sway command parser."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def border_spec(border: int = BORDER) -> str:
    return f"pixel {border}" if border > 0 else "none"


def _wm_prefloat() -> None:
    if _session() == "sway":
        _wm_command(f'[app_id="^{APP_ID}$"] floating enable')
    else:
        _wm_command(f'[class="^{APP_ID}$"] floating enable')


def _wm_place_window(window: dict[str, JsonValue]) -> None:
    info = cast(dict[str, Any], window)
    node = info.get("node") or {}
    con_id = node.get("id")
    if con_id is None:
        raise RuntimeError("dropdown window has no window manager container id")

    workspace = _wm_focused_workspace()
    name = str(workspace.get("name") or "")
    rect = _wm_geometry_rect(workspace)
    x, y, width, height = compute_geometry(rect)

    if _session() == "sway":
        criteria = f'[con_id="{con_id}"]'
        # Sway applies floating/resize asynchronously; send one command list
        # so the resize and move are applied to the same floating window.
        _wm_command(
            f"{criteria} move container to workspace {quote_i3(name)}, "
            f"floating enable, border {border_spec()}, "
            f"resize set {width} px {height} px, "
            f"move absolute position {x}px {y}px, focus"
        )
    else:
        criteria = f"[con_id={con_id}]"
        commands = (
            f"{criteria} move container to workspace {quote_i3(name)}",
            f"{criteria} floating enable",
            f"{criteria} border {border_spec()}",
            f"{criteria} move position {x}px {y}px",
            f"{criteria} resize set {width}px {height}px",
            f"{criteria} focus",
        )
        for command in commands:
            _wm_command(command)
    log(
        f"placed dropdown window {con_id} on workspace {name!r} "
        f"({width}x{height}+{x}+{y})"
    )


def place_window(window: dict[str, JsonValue]) -> None:
    session = _session()
    if session == "plasma":
        _kwin_place_window(window)
    elif session in ("i3", "sway"):
        _wm_place_window(window)
    else:
        _niri_place_window(window)


def show() -> None:
    session = _session()
    if session in ("i3", "sway"):
        _wm_require()
    ensure_server()
    ensure_window()

    proc = kitty_remote(
        "resize-os-window", "--action=show", "--match", "all", timeout=3.0
    )
    if proc.returncode != 0:
        raise RuntimeError(f"could not show kitty window: {_detail(proc)}")

    if session == "i3":
        try:
            _wm_prefloat()
        except Exception as exc:
            log(f"could not pre-float dropdown: {exc}")

    place_window(wait_for_window(5.0))


def hide() -> None:
    if not server_alive():
        return
    if not has_terminal(kitty_ls()):
        return

    proc = kitty_remote(
        "resize-os-window", "--action=hide", "--match", "all", timeout=3.0
    )
    if proc.returncode != 0:
        raise RuntimeError(f"could not hide kitty window: {_detail(proc)}")

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            if find_window() is None:
                break
        except Exception:
            break
        time.sleep(0.05)
    log("hid dropdown")


def toggle() -> None:
    session = _session()
    window = find_window()
    if window is None:
        show()
        return

    if session == "plasma":
        if window.get("minimized") or window.get("on_current_desktop") is False:
            place_window(window)
        else:
            hide()
        return

    if session in ("i3", "sway"):
        workspace = window.get("workspace") or {}
        node = window.get("node") or {}
        focused = _wm_focused_workspace()
        if (
            isinstance(workspace, dict)
            and isinstance(node, dict)
            and workspace.get("name") == focused.get("name")
            and node.get("focused")
        ):
            hide()
        else:
            place_window(window)
        return

    workspace = _niri_focused_workspace()
    if window.get("workspace_id") == workspace.get("id"):
        hide()
    else:
        place_window(window)


def kitty_server_pids() -> list[int]:
    """Find the hidden kitty server belonging to this application."""
    pids: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text(encoding="utf-8").strip() != "kitty":
                continue
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        argv = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
        if "--start-as=hidden" not in argv:
            continue
        group = None
        for index, arg in enumerate(argv):
            if arg == "--instance-group" and index + 1 < len(argv):
                group = argv[index + 1]
            elif arg.startswith("--instance-group="):
                group = arg.split("=", 1)[1]
        if group == INSTANCE_GROUP:
            pids.append(int(entry.name))
    return pids


def close_terminal() -> None:
    if server_alive():
        proc = kitty_remote("close-window", "--match", "all", timeout=3.0)
        if proc.returncode != 0:
            log(f"kitty close-window failed: {_detail(proc)}")
    time.sleep(0.2)
    for pid in kitty_server_pids():
        try:
            os.kill(pid, signal.SIGTERM)
            log(f"stopped kitty server pid {pid}")
        except OSError:
            pass


def acquire_lock(path: Path, *, quiet: bool = False) -> int | None:
    """Acquire a non-blocking exclusive flock. Returns the fd or None."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        if not quiet:
            log(f"cannot open lock {path}: {exc}")
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        os.close(fd)
        return None


def tray_service_running() -> bool:
    fd = acquire_lock(TRAY_LOCK, quiet=True)
    if fd is None:
        return True
    os.close(fd)
    return False


def tray_binary() -> str | None:
    """Locate the native X11 XEmbed tray helper used by the i3 backend."""
    override = os.environ.get("KITTY_DROPDOWN_TRAY_BIN") or os.environ.get(
        "I3_KITTY_DROPDOWN_TRAY_BIN"
    )
    if override and os.access(override, os.X_OK):
        return override

    found = shutil.which("kitty-dropdown-tray")
    if found:
        return found

    candidates = [
        Path(sys.argv[0]).resolve().with_name("kitty-dropdown-tray"),
        Path.home() / ".local" / "bin" / "kitty-dropdown-tray",
        Path(__file__).resolve().parents[2] / "tray" / "kitty-dropdown-tray",
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def ensure_tray_running() -> None:
    """Start the tray appropriate for the session if it is not running."""
    if _tray_disabled():
        return
    if tray_service_running():
        return

    if _session() == "i3":
        if not os.environ.get("DISPLAY"):
            return
        path = tray_binary()
        if not path:
            log("native tray helper not found; hotkey-only mode")
            return
        try:
            _ = subprocess.Popen(
                [path],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
            log("started native tray helper")
        except OSError as exc:
            log(f"could not start tray helper: {exc}")
        return

    if not os.environ.get("WAYLAND_DISPLAY") or not os.environ.get(
        "DBUS_SESSION_BUS_ADDRESS"
    ):
        return
    try:
        _ = subprocess.Popen(
            [sys.executable, "-m", "kitty_dropdown"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        log("started tray service")
    except OSError as exc:
        log(f"could not start tray service: {exc}")


def current_state() -> str:
    """Return visible, hidden, or stopped."""
    try:
        if find_window() is not None:
            return "visible"
    except Exception:
        return "stopped"

    if has_terminal(kitty_ls()):
        return "hidden"
    return "stopped"
