"""Call the PlantMcpDispatch plugin in a specific open drawing.

The plugin runs in the context of the document that receives the
MCPPLANTDISPATCH command, so commands must be sent to the right drawing:
writing properties with the wrong sheet active reports success and persists
nothing. `doc` selects the drawing by a substring of its name (and, if a
project folder is given, only among drawings inside that folder: two open
drawings with the same file name from different copies of a project is a
real failure mode). Without `doc`, the active document is used.

File protocol (shared with the upstream backend): the request is written to
<IPC_DIR>/autocad_mcp_plant_cmd_<id>.json as {"request_id","command","params","ts"}
and the plugin answers in autocad_mcp_plant_result_<id>.json as
{"request_id","ok","payload","error"}.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path

from autocad_mcp.config import IPC_DIR

CMD_PREFIX = "autocad_mcp_plant_cmd_"
RES_PREFIX = "autocad_mcp_plant_result_"
TRIGGER = "MCPPLANTDISPATCH\n"
DEFAULT_TIMEOUT = float(os.environ.get("AUTOCAD_MCP_PID_TIMEOUT", "240"))

_lock = threading.Lock()


class PluginError(RuntimeError):
    """The plugin answered ok=false."""


def _acad():
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    return win32com.client.GetActiveObject("AutoCAD.Application")


def com_retry(fn, tries: int = 20, delay: float = 1.2, what: str = "COM call"):
    """Run fn(app) with a fresh AutoCAD COM object on every attempt.

    pywin32 caches a failed dispatch; re-fetching the application object on
    each try is what makes calls survive AutoCAD being busy.
    """
    last = None
    for _ in range(tries):
        try:
            return fn(_acad())
        except Exception as exc:  # noqa: BLE001 - COM raises many types
            last = exc
            time.sleep(delay)
    raise RuntimeError(f"{what} failed after {tries} tries: {last}")


def plant_window():
    """Handle of the visible Plant 3D main window, or None."""
    import win32gui

    found = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and "plant 3d" in win32gui.GetWindowText(h).lower():
            found.append(h)
        return True

    win32gui.EnumWindows(cb, None)
    return found[0] if found else None


def restore_window():
    """Maximize Plant 3D if minimized: a minimized window rejects COM calls
    ("call was rejected by callee", -2147418111)."""
    import ctypes

    h = plant_window()
    if h and ctypes.windll.user32.IsIconic(h):
        ctypes.windll.user32.ShowWindow(h, 3)  # SW_MAXIMIZE
        time.sleep(1.0)
    return h


def find_document(app, doc: str | None, project_dir: str | None = None):
    """Pick the target document: by name substring (inside project_dir when
    given), or the active one. Ambiguity is an error, never a silent choice."""
    docs = app.Documents
    if docs.Count == 0:
        docs.Add()
    if not doc:
        try:
            target = app.ActiveDocument
            _ = target.Name
            return target
        except Exception:  # noqa: BLE001
            return docs.Item(docs.Count - 1)
    root = os.path.normcase(os.path.abspath(project_dir)) if project_dir else ""
    hits = []
    for i in range(docs.Count):
        d = docs.Item(i)
        if doc.lower() not in d.Name.lower():
            continue
        try:
            full = os.path.normcase(d.FullName)
        except Exception:  # noqa: BLE001
            full = ""
        if root and full and not full.startswith(root):
            continue
        hits.append(d)
    if not hits:
        where = f" inside {project_dir}" if project_dir else ""
        raise RuntimeError(f"no open drawing matches {doc!r}{where}")
    if len(hits) > 1:
        names = []
        for d in hits:
            try:
                names.append(d.FullName)
            except Exception:  # noqa: BLE001
                names.append(d.Name)
        raise RuntimeError(f"{doc!r} matches {len(hits)} open drawings: {names}")
    return hits[0]


def _trigger(doc: str | None, project_dir: str | None) -> str:
    restore_window()

    def go(app):
        target = find_document(app, doc, project_dir)
        target.Activate()
        target.SendCommand(TRIGGER)
        return target.Name

    return com_retry(go, what="MCPPLANTDISPATCH trigger")


def call(command: str, params: dict | None = None, doc: str | None = None,
         project_dir: str | None = None, timeout: float | None = None) -> dict:
    """Run one plugin command and return its payload (raises on ok=false)."""
    timeout = timeout or DEFAULT_TIMEOUT
    ipc = Path(IPC_DIR)
    ipc.mkdir(parents=True, exist_ok=True)
    rid = uuid.uuid4().hex[:12]
    cmd_path = ipc / f"{CMD_PREFIX}{rid}.json"
    res_path = ipc / f"{RES_PREFIX}{rid}.json"
    tmp = ipc / f"{CMD_PREFIX}{rid}.writing"
    with _lock:
        tmp.write_text(json.dumps({"request_id": rid, "command": command,
                                   "params": params or {}, "ts": time.time()},
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, cmd_path)
        try:
            drawing = _trigger(doc, project_dir)
            deadline = time.time() + timeout
            while time.time() < deadline:
                if res_path.exists():
                    time.sleep(0.08)
                    try:
                        data = json.loads(res_path.read_text(encoding="utf-8"))
                    except (json.JSONDecodeError, OSError):
                        time.sleep(0.2)
                        continue
                    if not data.get("ok"):
                        raise PluginError(str(data.get("error")))
                    payload = data.get("payload")
                    if isinstance(payload, dict):
                        payload.setdefault("_drawing", drawing)
                    return payload
                time.sleep(0.25)
            raise TimeoutError(f"no answer from the plugin in {timeout:.0f}s "
                               f"(command {command!r}, drawing {drawing!r})")
        finally:
            for p in (cmd_path, res_path, tmp):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
