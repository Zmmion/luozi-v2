"""PyInstaller runtime hook: give the windowed exe usable stdout / stderr.

Why this exists
---------------
A PyInstaller ``--windowed`` build is a GUI-subsystem executable: when it is
started without redirected standard handles, ``sys.stdout`` and ``sys.stderr``
are ``None``.  In Luozi v2:

* ``--self-check`` prints its JSON report after writing the report file
  (``app.py`` -> ``self_check``), and
* ``--voice`` (the realtime voice front desk, launched by the GUI as
  ``LuoziV2.exe --voice ...`` with CREATE_NEW_CONSOLE) prints progress and the
  final answer via ``print(...)``.

Writing to a ``None`` stream raises ``AttributeError: 'NoneType' object has no
attribute 'write'`` - which would make the packaged self-check exit non-zero
even though the report says ``ok: true``, and would break the voice console.
The old Luozi launcher solved this with a ``_ensure_std_streams()`` helper;
this runtime hook gives the v2 build the same protection without touching
application code (``luozi_v2/app.py`` stays unchanged).

What it does (runs before ``luozi_v2.app.main``):
  1. If the parent gave us usable handles (pipe / file / console), reopen them.
  2. In ``--voice`` mode make sure a console exists (the GUI spawns it with
     CREATE_NEW_CONSOLE; otherwise AllocConsole) and open CONOUT$ / CONIN$.
  3. Otherwise (``--self-check`` from a terminal, or the GUI) try to attach to
     the parent console; if there is none, redirect to os.devnull.

Never raises, never blocks, does nothing when standard streams are already
usable (running from source, or when stdout/stderr are redirected to a pipe).
"""


def _luozi_ensure_std_streams() -> None:  # noqa: C901 - small self-contained hook
    import os
    import sys

    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        import ctypes
        from ctypes import wintypes

        try:
            import msvcrt
        except Exception:
            msvcrt = None  # type: ignore[assignment]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetStdHandle.restype = wintypes.HANDLE
        k32.GetStdHandle.argtypes = [wintypes.DWORD]
        k32.GetFileType.restype = wintypes.DWORD
        k32.GetFileType.argtypes = [wintypes.HANDLE]
        k32.GetConsoleWindow.restype = wintypes.HWND
        k32.AttachConsole.restype = wintypes.BOOL
        k32.AttachConsole.argtypes = [wintypes.DWORD]
        k32.AllocConsole.restype = wintypes.BOOL

        STD_OUTPUT_HANDLE = 0xFFFFFFF5  # (DWORD)-11
        STD_ERROR_HANDLE = 0xFFFFFFF4   # (DWORD)-12

        def _valid_handle(handle):
            if not handle:
                return False
            value = int(handle) & 0xFFFFFFFFFFFFFFFF
            return value not in (0, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFE)

        # 1) reuse handles the parent gave us: redirected file / pipe / console
        if msvcrt is not None:
            for name, which in (("stdout", STD_OUTPUT_HANDLE), ("stderr", STD_ERROR_HANDLE)):
                if getattr(sys, name) is not None:
                    continue
                try:
                    handle = k32.GetStdHandle(which)
                    if not _valid_handle(handle):
                        continue
                    if k32.GetFileType(handle) not in (1, 2, 3):  # disk / char / pipe
                        continue
                    fd = msvcrt.open_osfhandle(int(handle), os.O_WRONLY)
                    setattr(sys, name, os.fdopen(fd, "w", encoding="utf-8", errors="replace", buffering=1))
                except Exception:
                    pass
        if sys.stdout is not None and sys.stderr is not None:
            return

        args = list(getattr(sys, "argv", []) or [])
        voice_mode = "--voice" in args[1:]

        # 2) --voice: make sure a console exists for the front desk
        if voice_mode and not k32.GetConsoleWindow():
            try:
                k32.AllocConsole()
            except Exception:
                pass

        # 3) self-check / GUI launched from a terminal: attach to its console
        if not k32.GetConsoleWindow():
            try:
                k32.AttachConsole(0xFFFFFFFF)  # ATTACH_PARENT_PROCESS
            except Exception:
                pass

        if k32.GetConsoleWindow():
            for name in ("stdout", "stderr"):
                if getattr(sys, name) is None:
                    try:
                        setattr(sys, name, open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1))
                    except Exception:
                        pass
            if sys.stdin is None:
                try:
                    sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
                except Exception:
                    pass
    except Exception:
        pass

    # 4) final fallback: os.devnull so print()/logging never raise
    try:
        import sys

        for name in ("stdout", "stderr"):
            if getattr(sys, name) is None:
                try:
                    setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
                except Exception:
                    pass
        if sys.stdin is None:
            try:
                sys.stdin = open(os.devnull, "r", encoding="utf-8")
            except Exception:
                pass
    except Exception:
        pass


_luozi_ensure_std_streams()
