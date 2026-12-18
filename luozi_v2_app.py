"""Top-level entry point for the packaged Luozi v2 desktop app.

PyInstaller executes the entry script as ``__main__`` (not as a package
module), so this tiny wrapper imports the real ``luozi_v2.app`` package and
calls its ``main()``.  Run from source either as:

    python -m luozi_v2.app
    python luozi_v2_app.py
"""

from __future__ import annotations

from luozi_v2.app import main


if __name__ == "__main__":
    raise SystemExit(main())
