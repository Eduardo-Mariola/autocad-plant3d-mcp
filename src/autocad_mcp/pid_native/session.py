"""Bring AutoCAD Plant 3D up in a state the plugin can work with.

Order that works (and why):
  1. launch acad.exe /product PLNT3D, with a dialog watcher running: the
     "unsigned executable" prompt of NETLOAD, a leftover "Drawing Recovery"
     or "Plant 3D Error Report" from a previous crash all block COM silently;
  2. wait until GetAcadState().IsQuiescent;
  3. open a drawing of the project (reuse it if already open: opening the same
     DWG twice makes both copies fail on Save, -2145320861);
  4. FILEDIA 0 -> NETLOAD "<dll>" -> FILEDIA 1;
  5. only then call plugin commands such as open_project (calling them before
     NETLOAD just waits for the timeout).
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time

from autocad_mcp.pid_native.ipc import _acad, com_retry, restore_window

ACAD_EXE = os.environ.get("AUTOCAD_MCP_ACAD_EXE",
                          r"C:\Program Files\Autodesk\AutoCAD 2027\acad.exe")
PLUGIN_DLL = os.environ.get("AUTOCAD_MCP_PLANT_DLL", "")

_TITLES = re.compile(r"security|unsigned|drawing recovery|recupera|autocad alert|alerta|"
                     r"error report|relat[oó]rio de erro|error aborting", re.I)
_BUTTONS = [
    re.compile(r"^always load$", re.I),
    re.compile(r"^load( once)?$", re.I),
    re.compile(r"^carregar", re.I),
    re.compile(r"^close$|^fechar$", re.I),
    re.compile(r"^ok$", re.I),
    re.compile(r"don't send|do not send|n[aã]o enviar", re.I),
]


def default_plugin_dll() -> str:
    """The plugin built from this repository, unless AUTOCAD_MCP_PLANT_DLL says otherwise."""
    if PLUGIN_DLL:
        return PLUGIN_DLL
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(os.path.join(here, "..", "..", ".."))
    return os.path.join(root, "plant3d-plugin", "bin", "Release", "PlantMcpDispatch.dll")


def dismiss_dialogs() -> list[str]:
    """One sweep over visible top-level windows: press the button that unblocks
    each known blocking dialog. Dialogs without buttons (Error Report) get WM_CLOSE."""
    import win32con
    import win32gui

    targets = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            t = win32gui.GetWindowText(h)
            if t and _TITLES.search(t):
                targets.append((h, t))
        return True

    win32gui.EnumWindows(cb, None)
    acted = []
    for h, title in targets:
        children = []

        def ccb(c, _):
            children.append((c, win32gui.GetClassName(c), win32gui.GetWindowText(c)))
            return True

        try:
            win32gui.EnumChildWindows(h, ccb, None)
        except Exception:  # noqa: BLE001
            pass
        pressed = False
        for c, cls, txt in children:
            if "button" not in cls.lower():
                continue
            label = txt.replace("&", "").strip()
            if any(rx.match(label) for rx in _BUTTONS):
                win32gui.SendMessage(c, win32con.BM_CLICK, 0, 0)
                acted.append(f"{title[:50]} -> {label}")
                pressed = True
                time.sleep(0.4)
                break
        if not pressed and "error report" in title.lower():
            win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
            acted.append(f"{title[:50]} -> WM_CLOSE")
    return acted


class DialogWatcher:
    """Background thread that keeps dismissing blocking dialogs for `seconds`."""

    def __init__(self, seconds: float = 300.0):
        self.seconds = seconds
        self.log: list[str] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="p3d-dialogs")

    def _run(self):
        end = time.time() + self.seconds
        while time.time() < end and not self._stop.is_set():
            try:
                self.log.extend(dismiss_dialogs())
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.5)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()


def is_running() -> bool:
    """True if an acad.exe process exists — even one still loading and not yet
    answering COM. Checking COM alone launches a second AutoCAD while the first is
    starting, and two instances fight over the COM registration."""
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq acad.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=30).stdout
        if "acad.exe" in out.lower():
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        _acad()
        return True
    except Exception:  # noqa: BLE001
        return False


def wait_quiescent(max_seconds: float = 360.0) -> float:
    t0 = time.time()
    while time.time() - t0 < max_seconds:
        try:
            if _acad().GetAcadState().IsQuiescent:
                return round(time.time() - t0, 1)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(4)
    raise TimeoutError(f"AutoCAD did not become idle in {max_seconds:.0f}s")


def open_drawing(path: str):
    """Open a DWG or activate it if it is already open (never open it twice)."""
    path = os.path.abspath(path)

    def go(app):
        docs = app.Documents
        for i in range(docs.Count):
            d = docs.Item(i)
            try:
                same = os.path.normcase(d.FullName) == os.path.normcase(path)
            except Exception:  # noqa: BLE001
                same = d.Name.lower() == os.path.basename(path).lower()
            if same:
                d.Activate()
                return d.Name
        d = docs.Open(path)
        d.Activate()
        return d.Name

    return com_retry(go, what=f"open {os.path.basename(path)}")


def netload(dll: str | None = None) -> str:
    dll = dll or default_plugin_dll()
    if not os.path.isfile(dll):
        raise FileNotFoundError(f"plugin DLL not found: {dll} (build plant3d-plugin first)")

    def go(app):
        docs = app.Documents
        if docs.Count == 0:
            docs.Add()
        d = app.ActiveDocument
        d.SendCommand("FILEDIA\n0\n")
        time.sleep(0.4)
        d.SendCommand(f'NETLOAD\n"{dll}"\n')
        time.sleep(1.5)
        d.SendCommand("FILEDIA\n1\n")
        return d.Name

    restore_window()
    return com_retry(go, what="NETLOAD")


def start(drawing: str | None = None, dll: str | None = None,
          max_wait: float = 420.0) -> dict:
    """Launch (or reuse) Plant 3D, open `drawing`, NETLOAD the plugin."""
    watcher = DialogWatcher(max_wait + 120).start()
    launched = False
    if not is_running():
        if not os.path.isfile(ACAD_EXE):
            raise FileNotFoundError(f"acad.exe not found: {ACAD_EXE} (set AUTOCAD_MCP_ACAD_EXE)")
        subprocess.Popen([ACAD_EXE, "/product", "PLNT3D", "/language", "en-US"])
        launched = True
    waited = wait_quiescent(max_wait)
    opened = open_drawing(drawing) if drawing else None
    loaded_in = netload(dll)
    time.sleep(3)
    return {"launched": launched, "idle_after_s": waited, "drawing": opened,
            "netload_in": loaded_in, "dialogs_dismissed": list(watcher.log)}


def quit_autocad(save: bool = False) -> dict:
    """Close every drawing (without saving unless asked) and quit AutoCAD."""
    def close_all(app):
        docs = app.Documents
        names = []
        for i in range(docs.Count - 1, -1, -1):
            d = docs.Item(i)
            names.append(d.Name)
            d.Close(bool(save))
            time.sleep(0.4)
        return names

    closed = com_retry(close_all, tries=15, delay=1.5, what="close drawings")
    try:
        com_retry(lambda app: app.Quit(), tries=5, delay=1.5, what="quit")
    except RuntimeError:
        pass
    return {"closed": closed}
