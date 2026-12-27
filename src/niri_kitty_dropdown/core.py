"""Core logic for niri-kitty-dropdown.

This module intentionally has no Qt imports, so the CLI can toggle the
dropdown without starting a graphical toolkit.
"""

from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TypeAlias, cast

APP_ID = "kitty-dropdown"
INSTANCE_GROUP = "niri-kitty-dropdown"
DEFAULT_PERCENT = 85
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
STATE_DIR = Path(
    os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))
) / "niri-kitty-dropdown"
SOCKET = RUNTIME_DIR / "niri-kitty-dropdown.sock"
TOGGLE_LOCK = RUNTIME_DIR / "niri-kitty-dropdown-toggle.lock"
TRAY_LOCK = RUNTIME_DIR / "niri-kitty-dropdown-tray.lock"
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


PERCENT = clamp_percent(os.environ.get("KITTY_DROPDOWN_PERCENT"))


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


def _run(argv: list[str], *, timeout: float = 3.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv, capture_output=True, text=True, timeout=timeout, check=False
    )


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
    return _run(["kitty", "@", "--to", f"unix:{SOCKET}", *args], timeout=timeout)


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
    command = [
        "kitty",
        "--single-instance",
        "--instance-group",
        INSTANCE_GROUP,
        "--class",
        APP_ID,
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
    command = [
        "kitty",
        "--single-instance",
        "--instance-group",
        INSTANCE_GROUP,
        "--class",
        APP_ID,
    ]
    with KITTY_LOG.open("ab") as kitty_log:
        _ = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=kitty_log,
            stderr=kitty_log,
            start_new_session=True,
            close_fds=True,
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


def focused_workspace() -> dict[str, JsonValue]:
    workspaces = niri_json("workspaces")
    if not isinstance(workspaces, list):
        raise RuntimeError("invalid workspaces response from niri")
    for workspace in workspaces:
        if isinstance(workspace, dict) and workspace.get("is_focused"):
            return workspace
    raise RuntimeError("no focused niri workspace")


def focused_output_name() -> str:
    data = niri_json("focused-output")
    name = data.get("name") if isinstance(data, dict) else None
    if not name:
        raise RuntimeError("cannot determine focused niri output")
    return str(name)


def find_window() -> dict[str, JsonValue] | None:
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


def wait_for_window(timeout: float = 3.0) -> dict[str, JsonValue]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        window = find_window()
        if window:
            return window
        time.sleep(0.1)
    raise RuntimeError("dropdown window did not appear in niri")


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


def place_window(window: dict[str, JsonValue]) -> None:
    raw_window_id = window.get("id")
    if not isinstance(raw_window_id, int):
        raise RuntimeError("dropdown window has no id")
    window_id = str(raw_window_id)
    workspace = focused_workspace()
    output = focused_output_name()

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


def show() -> None:
    ensure_server()
    ensure_window()

    proc = kitty_remote(
        "resize-os-window", "--action=show", "--match", "all", timeout=3.0
    )
    if proc.returncode != 0:
        raise RuntimeError(f"could not show kitty window: {_detail(proc)}")

    place_window(wait_for_window(5.0))


def hide() -> None:
    if not server_alive():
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
    window = find_window()
    if window is None:
        show()
        return

    workspace = focused_workspace()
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


def ensure_tray_running() -> None:
    """Start the tray service if it is not already running."""
    if tray_service_running():
        return
    if not os.environ.get("WAYLAND_DISPLAY") or not os.environ.get(
        "DBUS_SESSION_BUS_ADDRESS"
    ):
        return
    try:
        _ = subprocess.Popen(
            [sys.executable, "-m", "niri_kitty_dropdown"],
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
