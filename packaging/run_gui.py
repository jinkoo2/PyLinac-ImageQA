"""PyInstaller entry: GUI by default; ``service`` / ``watch`` for the watcher."""

from pylinac_imageqa.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
