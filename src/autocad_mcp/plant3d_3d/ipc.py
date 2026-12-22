"""File IPC with the Bz3d plugin (3D model: structure, equipment, trims, pipes).

The plugin reads ``C:/temp/bz3d_cmd.json`` ({"op", "params"}) when its command
``BZ3D_V<n>`` runs, and writes ``C:/temp/bz3d_res.json`` ({"ok", "payload", "error"}).
The version is part of the command and DLL name, so a new build loads with NETLOAD
without closing AutoCAD. Set ``BZ3D_VER`` to the loaded version.

Environment:
    BZ3D_VER   version of the loaded DLL (default 20)
    BZ3D_DLL   path of the DLL (default: bz3d-plugin/bin/Release/Bz3d_v<VER>.dll in this repo)
    BZ3D_DOC   part of the drawing name the calls go to (default: active drawing)
    ACAD_EXE   acad.exe (default AutoCAD 2027)
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import threading
import time
from pathlib import Path

VER = int(os.environ.get("BZ3D_VER", "20"))
REPO = Path(__file__).resolve().parents[3]
DLL = os.environ.get("BZ3D_DLL") or str(REPO / "bz3d-plugin" / "bin" / "Release" / f"Bz3d_v{VER}.dll")
ACAD = os.environ.get("ACAD_EXE", r"C:\Program Files\Autodesk\AutoCAD 2027\acad.exe")
CMDF = Path(r"C:\temp\bz3d_cmd.json")
RESF = Path(r"C:\temp\bz3d_res.json")


def _com():
    import pythoncom
    import win32com.client as w

    pythoncom.CoInitialize()
    return w.GetActiveObject("AutoCAD.Application")


def _window():
    import win32gui

    found = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and "plant 3d" in win32gui.GetWindowText(h).lower():
            found.append(h)
        return True

    win32gui.EnumWindows(cb, None)
    return found[0] if found else None


def maximize() -> None:
    """A minimized Plant 3D window rejects COM calls."""
    h = _window()
    if h:
        if ctypes.windll.user32.IsIconic(h):
            ctypes.windll.user32.ShowWindow(h, 9)
        ctypes.windll.user32.ShowWindow(h, 3)


def _doc(app, hint):
    docs = app.Documents
    if not hint:
        return app.ActiveDocument
    hits = [docs.Item(i) for i in range(docs.Count) if hint.lower() in docs.Item(i).FullName.lower()]
    if len(hits) != 1:
        raise RuntimeError(f"doc hint {hint!r} matched {len(hits)} drawings")
    return hits[0]


def quiet(timeout: float = 600) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if _com().GetAcadState().IsQuiescent:
                return True
        except Exception:
            pass
        time.sleep(1.0)
    return False


def send(text: str, doc: str | None = None, tries: int = 25) -> None:
    maximize()
    last = None
    for _ in range(tries):
        try:
            app = _com()
            d = _doc(app, doc)
            try:
                app.ActiveDocument = d
            except Exception:
                pass
            d.SendCommand(text)
            return
        except Exception as e:  # COM busy: retry
            last = e
            time.sleep(1.2)
    raise RuntimeError(f"SendCommand failed: {last}")


def unstick(wait: float = 20) -> bool:
    """A command left waiting for input blocks every later call: send ESC to the window."""
    if quiet(wait):
        return True
    h = _window()
    if h:
        for _ in range(3):
            ctypes.windll.user32.PostMessageW(h, 0x0100, 0x1B, 0)  # WM_KEYDOWN VK_ESCAPE
            time.sleep(0.3)
    return quiet(30)


def call(op: str, params: dict | None = None, doc: str | None = None, timeout: float = 900):
    """Run one plugin op and return its payload (raises on error or timeout)."""
    doc = doc or os.environ.get("BZ3D_DOC")
    CMDF.parent.mkdir(parents=True, exist_ok=True)
    RESF.unlink(missing_ok=True)
    tmp = CMDF.with_suffix(".tmp")
    tmp.write_text(json.dumps({"op": op, "params": params or {}}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, CMDF)
    unstick()
    # SendCommand returns only when the command ends; fire it in a thread and poll the result file.
    threading.Thread(target=send, args=(f"BZ3D_V{VER}\n", doc), daemon=True).start()
    t0 = time.time()
    while time.time() - t0 < timeout:
        if RESF.exists():
            time.sleep(0.2)
            try:
                r = json.loads(RESF.read_text(encoding="utf-8"))
                break
            except ValueError:
                pass
        time.sleep(0.3)
    else:
        unstick(1)
        raise TimeoutError(f"no answer from {op}")
    if not r.get("ok"):
        raise RuntimeError(f"{op}: {r.get('error')}")
    return r.get("payload")


def netload(dll: str = DLL, doc: str | None = None) -> None:
    """Load a plugin DLL. An unsigned DLL opens 'Security - Unsigned Executable File':
    the user must click 'Load Once' (never auto-confirm it)."""
    send("FILEDIA\n0\n", doc)
    time.sleep(0.6)
    send(f'NETLOAD\n"{dll}"\n', doc)
    time.sleep(2.0)
    quiet(120)
    send("FILEDIA\n1\n", doc)


def start(dll: str = DLL) -> None:
    """Launch Plant 3D if needed and load the plugin."""
    try:
        _com()
    except Exception:
        subprocess.Popen([ACAD, "/product", "PLNT3D", "/language", "en-US"])
        time.sleep(20)
    for _ in range(150):
        maximize()
        try:
            if _com().GetAcadState().IsQuiescent:
                break
        except Exception:
            pass
        time.sleep(4)
    else:
        raise RuntimeError("COM did not answer")
    netload(dll)
