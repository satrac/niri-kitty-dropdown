"""Command line entry point."""

from __future__ import annotations

import argparse
import os
from typing import cast

from . import __version__, core


class _Args(argparse.Namespace):
    toggle: bool = False
    show: bool = False
    hide: bool = False
    close_terminal: bool = False
    status: bool = False
    tray: bool = False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="kitty-dropdown",
        description=(
            "Tray-aware dropdown terminal for niri, KDE Plasma, i3 and Sway."
        ),
    )
    action = parser.add_mutually_exclusive_group()
    _ = action.add_argument(
        "--toggle",
        action="store_true",
        help="toggle the dropdown (the hotkey wrapper uses this)",
    )
    _ = action.add_argument(
        "--show", action="store_true", help="show and focus the dropdown"
    )
    _ = action.add_argument("--hide", action="store_true", help="hide the dropdown")
    _ = action.add_argument(
        "--close-terminal",
        action="store_true",
        help="close the kitty terminal and its server",
    )
    _ = action.add_argument(
        "--status",
        action="store_true",
        help="print visible, hidden or stopped",
    )
    _ = action.add_argument(
        "--tray",
        action="store_true",
        help="run the tray service explicitly",
    )
    _ = parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    args = cast(_Args, parser.parse_args(argv))

    if args.tray or not any(
        (args.toggle, args.show, args.hide, args.close_terminal, args.status)
    ):
        from .tray import run_tray

        return run_tray()

    if args.status:
        print(core.current_state())
        return 0

    fd = core.acquire_lock(core.TOGGLE_LOCK)
    if fd is None:
        # Another invocation is already toggling; drop this press.
        return 0
    try:
        if args.show:
            core.show()
        elif args.hide:
            core.hide()
        elif args.close_terminal:
            core.close_terminal()
        else:
            core.toggle()
    except Exception as exc:
        core.log(f"error: {exc}")
        return 1
    finally:
        os.close(fd)

    if args.toggle or args.show:
        core.ensure_tray_running()
    return 0
