"""Generic application launch resolution (Start Menu / Desktop shortcuts / exe).

Existing deterministic apps (calculator/explorer/wechat) keep their dedicated
paths in ``tools.py``.  This module resolves arbitrary apps such as 夸克:

* explicit ``.exe`` / ``.lnk`` / ``.bat`` / ``.cmd`` path;
* Start Menu (user + all users) and Desktop shortcuts;
* App Paths registry and ``PATH`` fallback.

Scoring prefers an exact shortcut stem (``夸克.lnk`` over ``夸克网盘.lnk``)
and **always excludes uninstall/repair shortcuts**.  No launching happens
here; ``ToolBox`` performs the launch and basic new-window observation.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Iterable

_APP_SUFFIXES = {".exe", ".lnk", ".bat", ".cmd"}
_UNINSTALL_WORDS = ("卸载", "uninstall", "修复", "repair", "remove")


def _default_roots() -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = []

    def add(source: str, raw: str | None) -> None:
        if raw:
            p = Path(raw)
            if p.is_dir():
                roots.append((source, p))

    add("start-menu-user", os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"))
    add("start-menu-all", os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs"))
    try:
        add("desktop-user", os.path.join(os.path.expanduser("~"), "Desktop"))
    except Exception:
        pass
    add("desktop-public", os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop"))
    add(
        "taskbar-pinned",
        os.path.join(
            os.environ.get("APPDATA", ""),
            r"Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar",
        ),
    )
    return roots


def _looks_uninstaller(text: Any) -> bool:
    folded = str(text or "").casefold()
    return any(word.casefold() in folded for word in _UNINSTALL_WORDS)


def _norm(text: Any) -> str:
    return " ".join(str(text or "").strip().strip("\"'“”‘’「」").split()).casefold()


def _shortcut_candidates(query: str, roots: Iterable[tuple[str, Path]] | None = None) -> list[dict[str, Any]]:
    q = _norm(query)
    if not q:
        return []
    out: list[dict[str, Any]] = []
    for source, root in list(roots if roots is not None else _default_roots()):
        try:
            if not Path(root).is_dir():
                continue
            links = list(Path(root).rglob("*.lnk"))
        except Exception:
            continue
        for link in links:
            stem = _norm(link.stem)
            if not stem or _looks_uninstaller(link.name):
                continue
            if stem == q:
                score = 0
            elif stem.startswith(q):
                score = 1
            elif q in stem:
                score = 2
            elif stem in q and len(stem) >= 2:
                score = 3
            else:
                continue
            # Slight preference for user Start Menu, then all-users Start Menu,
            # then desktop; exact-name score dominates.
            source_rank = {"start-menu-user": 0, "start-menu-all": 1, "desktop-user": 2, "desktop-public": 3, "taskbar-pinned": 4}.get(source, 5)
            out.append(
                {
                    "kind": "lnk",
                    "path": str(link),
                    "name": link.stem,
                    "source": source,
                    "score": score,
                    "source_rank": source_rank,
                }
            )
    out.sort(key=lambda c: (c["score"], c["source_rank"], len(c["name"]), c["path"].casefold()))
    return out


def _registry_app_path(query: str) -> str | None:
    """Look up HKCU/HKLM App Paths for an exe name; returns existing exe path."""

    if os.name != "nt":
        return None
    try:
        import winreg  # type: ignore
    except Exception:
        return None
    candidates = [query]
    if not query.casefold().endswith(".exe"):
        candidates.append(query + ".exe")
    for name in candidates:
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{name}") as k:
                    value, _typ = winreg.QueryValueEx(k, "")
                value = os.path.expandvars(str(value).strip().strip('"'))
                if value and os.path.isfile(value):
                    return value
            except OSError:
                continue
            except Exception:
                continue
    return None


def resolve_app_launch(query: Any, *, roots: Iterable[tuple[str, Path]] | None = None) -> dict[str, Any] | None:
    """Resolve user-spoken app name/path to a launch spec, or None if not found."""

    raw = str(query or "").strip().strip("\"'“”‘’「」").strip()
    if not raw:
        return None
    if _looks_uninstaller(raw):
        return None

    # 1) explicit file / shortcut path
    try:
        p = Path(raw).expanduser()
        if p.is_file() and p.suffix.casefold() in _APP_SUFFIXES and not _looks_uninstaller(p.name):
            return {
                "kind": "lnk" if p.suffix.casefold() == ".lnk" else "exe",
                "path": str(p.resolve()),
                "name": p.stem,
                "source": "explicit-path",
                "score": -1,
            }
    except Exception:
        pass

    # 2) shortcuts (Start Menu / Desktop / taskbar)
    shortcuts = _shortcut_candidates(raw, roots)
    if shortcuts:
        best = shortcuts[0]
        return {k: best[k] for k in ("kind", "path", "name", "source", "score")}
    # Try removing a trailing "应用"/"软件" spoken suffix.
    cleaned = _norm(raw)
    for suffix in ("应用", "软件", "程序", "app"):
        if cleaned.endswith(suffix) and len(cleaned) > len(suffix) + 1:
            alt = cleaned[: -len(suffix)].strip()
            shortcuts = _shortcut_candidates(alt, roots)
            if shortcuts:
                best = shortcuts[0]
                return {k: best[k] for k in ("kind", "path", "name", "source", "score")}

    # 3) App Paths registry
    reg = _registry_app_path(raw)
    if reg:
        return {"kind": "exe", "path": reg, "name": Path(reg).stem, "source": "app-paths-registry", "score": 5}

    # 4) PATH / direct exe name
    for cand in (raw, raw + ".exe"):
        found = shutil.which(cand)
        if found and os.path.isfile(found) and not _looks_uninstaller(os.path.basename(found)):
            return {"kind": "exe", "path": os.path.abspath(found), "name": Path(found).stem, "source": "PATH", "score": 6}

    return None


def _title_matches(query: str, title: Any) -> bool:
    q = _norm(query)
    t = _norm(title)
    if not q or not t:
        return False
    return q == t or q in t or (len(t) >= 2 and t in q)


def launch_generic_app(query: str, *, timeout: float = 15.0, before_windows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Resolve + launch an arbitrary app and wait (basically) for its window.

    Returns a plain dict with ok/verified/summary/data/error.  This is basic
    launch feedback only (window appears + focus), not an extra verification
    layer.  Existing windows whose title matches the query are focused.
    """

    import time

    from . import _winhelp as W

    raw = str(query or "").strip()
    name = _norm(raw)
    spec = resolve_app_launch(raw)
    data: dict[str, Any] = {
        "app": "generic",
        "app_name": raw,
        "launch": spec,
        "window": None,
        "already_running": False,
        "via": "generic",
    }
    if not raw:
        msg = "app 不能为空"
        return {"ok": False, "verified": False, "summary": msg, "data": data, "error": msg}
    if spec is None:
        msg = (
            f"未找到应用「{raw}」的启动方式：开始菜单/桌面没有匹配快捷方式，App Paths/PATH 也没有对应可执行文件。"
            "请提供更完整的应用名或安装路径；也可以观察桌面后用 desktop_click 点图标。"
        )
        return {"ok": False, "verified": False, "summary": msg, "data": data, "error": msg}

    before = before_windows if before_windows is not None else W.list_windows()
    before_ids = {int(w["hwnd"]) for w in before if w.get("hwnd") is not None}
    # Focus an already-running matching window (never an uninstaller).
    existing = [
        w for w in before
        if w.get("hwnd") is not None
        and _title_matches(raw, w.get("title"))
        and not _looks_uninstaller(w.get("title"))
    ]
    if existing:
        target = existing[0]
        hwnd = int(target["hwnd"])
        try:
            fg_ok = W.foreground_hwnd() == hwnd or W.focus_window(hwnd, 2.5)
        except Exception:
            fg_ok = False
        win = {"hwnd": hwnd, "title": str(target.get("title") or "")}
        data.update({"window": win, "already_running": True, "foreground": bool(fg_ok)})
        if fg_ok:
            return {"ok": True, "verified": True, "summary": f"应用「{raw}」已在运行，已聚焦窗口「{win['title']}」（hwnd={hwnd}）", "data": data, "error": None}
        msg = f"找到应用「{raw}」的窗口「{win['title']}」但未能切到前台（hwnd={hwnd}）"
        return {"ok": False, "verified": False, "summary": msg, "data": data, "error": msg}

    try:
        if spec["kind"] == "lnk":
            os.startfile(spec["path"])  # type: ignore[attr-defined]
        else:
            W.spawn_detached([spec["path"]], cwd=os.path.dirname(spec["path"]) or None)
    except Exception as exc:  # noqa: BLE001
        msg = f"启动应用「{raw}」失败（{spec.get('source')}: {spec.get('path')}）：{exc}"
        return {"ok": False, "verified": False, "summary": msg, "data": data, "error": str(exc)}

    deadline = time.monotonic() + max(2.0, float(timeout))
    target: dict[str, Any] | None = None
    seen_uninstaller: str | None = None
    while time.monotonic() < deadline:
        now = W.list_windows()
        new = [
            w for w in now
            if w.get("hwnd") is not None and int(w["hwnd"]) not in before_ids and W.is_window_visible(int(w["hwnd"]))
        ]
        for w in new:
            if _looks_uninstaller(w.get("title")):
                seen_uninstaller = str(w.get("title") or "")
                try:
                    W.post_close(int(w["hwnd"]))
                except Exception:
                    pass
                continue
        new = [w for w in new if not _looks_uninstaller(w.get("title"))]
        if new:
            fg = W.foreground_hwnd()
            target = next((w for w in new if int(w["hwnd"]) == fg), None)
            target = target or next((w for w in new if _title_matches(raw, w.get("title"))), None) or new[0]
            break
        time.sleep(0.25)
    if target is None:
        msg = f"已尝试启动「{raw}」（{spec.get('source')}: {spec.get('path')}），但 {timeout:g}s 内未发现新窗口。"
        if seen_uninstaller:
            msg += f"（检测到并关闭了卸载/修复窗口「{seen_uninstaller}」，未把它当作应用）"
            data["safety_abort"] = "uninstaller_window"
        return {"ok": False, "verified": False, "summary": msg, "data": data, "error": msg}
    hwnd = int(target["hwnd"])
    try:
        focus_ok = W.foreground_hwnd() == hwnd or W.focus_window(hwnd, 3.0)
    except Exception:
        focus_ok = False
    time.sleep(0.2)
    win = {"hwnd": hwnd, "title": str(target.get("title") or "")}
    data.update({"window": win, "foreground": bool(focus_ok)})
    if focus_ok:
        return {
            "ok": True,
            "verified": True,
            "summary": f"已启动应用「{raw}」（{spec.get('source')}）并验证前台窗口「{win['title']}」（hwnd={hwnd}）",
            "data": data,
            "error": None,
        }
    msg = f"已启动应用「{raw}」，发现窗口「{win['title']}」（hwnd={hwnd}）但未能切到前台"
    return {"ok": False, "verified": False, "summary": msg, "data": data, "error": msg}


__all__ = ["resolve_app_launch", "launch_generic_app"]
