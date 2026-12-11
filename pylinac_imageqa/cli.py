"""Launch the window, or the import-folder watcher."""

from __future__ import annotations

import argparse
import logging
import os
import sys


KNOWN_COMMANDS = {"gui", "watch", "service"}
PARENT_FLAGS = {"-h", "--help", "-v", "--verbose"}


def _insert_command(tokens: list[str], command: str) -> list[str]:
    index = 0
    while index < len(tokens) and tokens[index] in PARENT_FLAGS:
        index += 1
    return tokens[:index] + [command] + tokens[index:]


def _take_settings(tokens: list[str]) -> tuple[str | None, list[str]]:
    """Pull ``--settings PATH`` out so it can sit before the subcommand."""
    path: str | None = None
    kept: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--settings" and index + 1 < len(tokens):
            path = tokens[index + 1]
            index += 2
            continue
        if token.startswith("--settings="):
            path = token.split("=", 1)[1]
            index += 1
            continue
        kept.append(token)
        index += 1
    return path, kept


def prepare_argv(argv: list[str] | None = None) -> list[str]:
    """Default to the GUI. ``--mode service`` and the service command start the watcher."""
    raw = list(sys.argv[1:] if argv is None else argv)
    settings, raw = _take_settings(raw)
    mode: str | None = None
    out: list[str] = []
    index = 0
    while index < len(raw):
        token = raw[index]
        if token == "--mode" and index + 1 < len(raw):
            mode = raw[index + 1].strip().lower()
            index += 2
            continue
        if token.startswith("--mode="):
            mode = token.split("=", 1)[1].strip().lower()
            index += 1
            continue
        out.append(token)
        index += 1
    existing = next((token for token in out if token in KNOWN_COMMANDS), None)
    if existing == "service":
        out = ["watch" if token == "service" else token for token in out]
        existing = "watch"
    wanted: str | None = None
    if mode in ("service", "watch"):
        wanted = "watch"
    elif mode == "gui":
        wanted = "gui"
    elif existing is None and not (out and out[0] in ("-h", "--help")):
        wanted = "gui"
    if wanted and existing is None:
        out = _insert_command(out, wanted)
    elif wanted and existing and existing != wanted:
        out = [wanted if token == existing else token for token in out]
    if settings is not None:
        out = ["--settings", settings, *out]
    return out


def _bind_console_streams() -> None:
    sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
    sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)


def connect_parent_console(argv: list[str] | None = None) -> bool:
    """Show text in the command prompt that started a windowed exe.

    The packaged program has no console, so ``--help`` would otherwise be
    discarded. Attaching the parent console prints into that prompt.
    Double-clicking the exe does not create one. A help request with no
    parent console opens its own.
    """
    if sys.stdout is not None and sys.stderr is not None:
        return False
    if os.name != "nt":
        return False
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        kernel.AttachConsole.argtypes = (ctypes.c_uint32,)
        kernel.AttachConsole.restype = ctypes.c_int
        kernel.AllocConsole.argtypes = ()
        kernel.AllocConsole.restype = ctypes.c_int
    except AttributeError:
        pass
    attached = bool(kernel.AttachConsole(0xFFFFFFFF))
    tokens = list(sys.argv[1:] if argv is None else argv)
    if not attached and any(token in ("-h", "--help") for token in tokens):
        attached = bool(kernel.AllocConsole())
    if not attached:
        return False
    _bind_console_streams()
    return True


def _ensure_stdio() -> None:
    """A windowed binary has no console, so stdout and stderr start as None."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    connect_parent_console(list(sys.argv[1:] if argv is None else argv))
    _ensure_stdio()
    parser = argparse.ArgumentParser(
        prog="pylinac-imageqa",
        epilog=(
            "With no command, opens the GUI. Use --mode service (or the watch command) "
            "to watch each machine import folder, import new cases, run analysis, and "
            "push them to DocuForms. A machine is watched only when its Watch switch is on. "
            "A case is analyzed only when that machine and phantom combination is checked. "
            "--settings PATH chooses settings.json and overrides PYLINAC_IMAGEQA_SETTINGS."
        ),
    )
    parser.add_argument(
        "--mode",
        choices=("gui", "service"),
        help="gui (default) or service (import folder watcher)",
    )
    parser.add_argument(
        "--settings",
        metavar="PATH",
        help="path to settings.json (overrides PYLINAC_IMAGEQA_SETTINGS)",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gui", help="open the ImageQA window")
    sub.add_parser("watch", help="watch import folders and process new cases")
    args = parser.parse_args(prepare_argv(argv))
    if str(args.settings or "").strip():
        os.environ["PYLINAC_IMAGEQA_SETTINGS"] = str(args.settings).strip()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    if args.cmd == "gui":
        from .gui import run_app

        return run_app()
    if args.cmd == "watch":
        from .settings import SettingsError
        from .watcher import watch

        try:
            watch()
        except KeyboardInterrupt:
            print("Watcher stopped.", file=sys.stderr)
            return 0
        except SettingsError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0
    return 2
