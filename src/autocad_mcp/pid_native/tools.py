"""MCP tools for native Plant 3D P&ID work: `pid_native` (authoring) and `pid_qa` (checks).

Registered from server.py with register(mcp).
"""

from __future__ import annotations

import asyncio
import os

from autocad_mcp.client import _json, _safe
from autocad_mcp.pid_native import dcf, geometry, ipc, numbering, routing, session

ToolResult = str | list

# friendly operation name -> plugin command
_PLUGIN_OPS = {
    "ping": "ping",
    "project_info": "project_info",
    "open_project": "open_project",
    "add_drawing": "add_drawing",
    "remove_drawing": "remove_drawing",
    "save": "save_doc",
    "dwg_assets": "dwg_assets",
    "asset_info": "asset_info",
    "add_asset": "add_asset",
    "add_control_valve": "add_cvalve",
    "new_line_group": "new_group",
    "add_line": "add_line",
    "add_line_in_group": "add_line_g",
    "assign_groups": "assign_groups",
    "add_offpage": "add_offpage",
    "opc_connect": "opc_connect",
    "opc_status": "opc_status",
    "set_props": "set_props",
    "set_vertices": "set_vertices",
    "move_entity": "move_entity",
    "erase": "erase",
    "own_asset": "own_asset",
    "clone_blocks": "clone_blocks",
    "add_annotation": "add_annotation",
    "check_annotation": "check_annotation",
    "locate": "locate",
    "unisolate": "unisolate",
    "pnid_probe": "pnid_probe",
}
_CONTROL_KEYS = ("doc", "project_dir", "timeout")


def _trim(obj, limit: int):
    """Cut long lists (keeping counts) so answers stay readable in context."""
    if limit is None or limit <= 0:
        return obj
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(v, list) and len(v) > limit:
                out[k] = [_trim(x, limit) for x in v[:limit]]
                out[f"{k}_omitted"] = len(v) - limit
            else:
                out[k] = _trim(v, limit)
        return out
    if isinstance(obj, list):
        return [_trim(x, limit) for x in obj]
    return obj


async def _plugin(command: str, data: dict) -> dict:
    params = {k: v for k, v in data.items() if k not in _CONTROL_KEYS}
    return await asyncio.to_thread(ipc.call, command, params, data.get("doc"),
                                   data.get("project_dir"), data.get("timeout"))


def _project(data: dict) -> str:
    """data.project (folder or .dcf) or data.project_dir, else the project of the active drawing."""
    if data.get("project") or data.get("project_dir"):
        return data.get("project") or data["project_dir"]

    def active_path(app):
        return app.ActiveDocument.FullName

    from autocad_mcp.plant3d_query import find_project_root

    path = ipc.com_retry(active_path, tries=3, delay=1.0, what="active drawing")
    return str(find_project_root(path))


async def _relations(data: dict) -> dict | None:
    """Links and parents from the project database; None when it is not at hand."""
    if not (data.get("project") or data.get("project_dir") or data.get("doc")):
        return None  # an inventory alone: never borrow the project of another drawing
    try:
        con = dcf.connect(await asyncio.to_thread(_project, data))
        try:
            return geometry.relations_from_dcf(con)
        finally:
            con.close()
    except Exception:  # noqa: BLE001 - the sheet checks still run without it
        return None


async def _inventory(data: dict) -> dict:
    if data.get("inventory"):
        return data["inventory"]
    if not data.get("doc"):
        raise ValueError("give data.doc (open drawing to read) or data.inventory (a dwg_assets payload)")
    return await _plugin("dwg_assets", {"doc": data["doc"], "project_dir": data.get("project_dir"),
                                        "timeout": data.get("timeout")})


def register(mcp) -> None:
    @mcp.tool(annotations={"title": "Plant 3D native P&ID authoring", "readOnlyHint": False})
    @_safe("pid_native")
    async def pid_native(operation: str, data: dict | None = None) -> ToolResult:
        """Build and edit real AutoCAD Plant 3D P&ID objects through the PlantMcpDispatch plugin.

        Every plugin operation accepts data.doc — a substring of the open drawing's name
        (e.g. "VC10.dwg") — and runs IN THAT DRAWING. Writing properties with the wrong sheet
        active reports success and persists nothing, so always pass doc. Optional:
        data.project_dir (only match drawings inside it), data.timeout (s, default 240).

        Session (no plugin needed):
          start           — launch/reuse Plant 3D, wait idle, open a drawing, NETLOAD the plugin,
                            dismissing blocking dialogs meanwhile. data: {drawing?, dll?}
          netload         — NETLOAD the plugin into the active drawing. data: {dll?}
          open_drawing    — open or activate a DWG (never twice). data: {path}
          dismiss_dialogs — one sweep over unsigned-DLL / Drawing Recovery / Error Report dialogs
          quit            — close all drawings (save? default false) and quit. data: {save?}

        Project and drawings:
          ping, project_info
          open_project    — data: {path, full_load?}
          add_drawing     — register DWGs in the project. data: {files: [...], titles?: {file: title}}
          remove_drawing, save (Save is the only thing that flushes property edits to the .dcf)

        Reading:
          dwg_assets      — every P&ID asset/line of the drawing with rowid, class, tag, style,
                            handle, position, extents, vertices. data: {classes?: [...]}
          asset_info      — data: {rowids: [...]} (connection points of symbols included)
          opc_status, check_annotation (data: {handles: [...]}), locate, unisolate, pnid_probe

        Building — order matters (equipment, off-page connectors, process lines, inline
        components ON the existing line, instrument bubbles, signal lines, tags):
          add_asset       — data: {style: "<exact style name>", items: [{at: [x,y], rotation?, scale?}]}
                            Rotation in radians. Style names come from AcPpAssetToolCatalog.atc.
          add_control_valve — data: {body, actuator, items: [{at, rotation?}]} (rotation ignored by Plant 3D)
          new_line_group  — data: {class?: "PipeLineGroup", count?}
          add_line        — data: {style, items: [{vertices: [[x,y],...]}], nozzle?, connections?, merge?}
                            Ends must sit exactly on the component outline (distance 0.000) or on a
                            nozzle to connect; the adder never links line to line (use a tee).
          add_line_in_group — data: {style, group, items: [{vertices, group?}]}
          assign_groups, add_offpage (data: {style, items: [{at, rotation?}]}), opc_connect
          set_props       — data: {items: [{rowid, props: {Name: value}}]} — the owning sheet must be
                            the targeted doc; the value must really change for labels to redraw
          set_vertices, move_entity (moving symbols outside the API breaks their connection
                            points), erase, own_asset
          clone_blocks    — bring label block definitions from another drawing. data: {from, blocks}
          add_annotation  — tag labels as blocks attached to the asset. data: {items: [{owner, block,
                            at, rotation?, scale?, attrs?}], layer?}
          call            — any other plugin command. data: {command, ...params}
        """
        data = dict(data or {})
        if operation == "start":
            res = await asyncio.to_thread(session.start, data.get("drawing"), data.get("dll"))
        elif operation == "netload":
            res = {"netload_in": await asyncio.to_thread(session.netload, data.get("dll"))}
        elif operation == "open_drawing":
            res = {"drawing": await asyncio.to_thread(session.open_drawing, data["path"])}
        elif operation == "dismiss_dialogs":
            res = {"dismissed": await asyncio.to_thread(session.dismiss_dialogs)}
        elif operation == "quit":
            res = await asyncio.to_thread(session.quit_autocad, bool(data.get("save", False)))
        elif operation == "call":
            command = data.pop("command")
            res = await _plugin(command, data)
        elif operation in _PLUGIN_OPS:
            res = await _plugin(_PLUGIN_OPS[operation], data)
        else:
            return _json({"ok": False, "error": f"unknown operation {operation!r}",
                          "operations": sorted(list(_PLUGIN_OPS) + ["start", "netload", "open_drawing",
                                                                      "dismiss_dialogs", "quit", "call"])})
        return _json({"ok": True, "operation": operation, "result": res})

    @mcp.tool(annotations={"title": "Plant 3D P&ID checks, routing and numbering plans",
                           "readOnlyHint": True})
    @_safe("pid_qa")
    async def pid_qa(operation: str, data: dict | None = None) -> ToolResult:
        """Read-only checks on a Plant 3D P&ID project and its sheets. Never writes.

        data.project: project folder (or its ProcessPower.dcf). If omitted, the project of the
        active drawing is used. data.sheet: optional sheet filter ("VC1" does not match "VC10").
        data.limit: cap on list lengths in the answer (default 200; 0 = everything).

        Database (ProcessPower.dcf, no AutoCAD needed):
          summary         — objects per sheet and class, annotation counts
          duplicate_tags  — repeated tags per table; tags with '?' (unregistered/incomplete)
          orphans         — objects in no relation at all (lost objects)
          line_groups     — the P&ID line list: number, service, sizes, specs, segments, gaps;
                            orphan groups that still hold a number
          control_loops   — loops from the signal-line graph; flags mixed loop numbers
          connectivity    — process segments with a free end, off-page connectors unpaired
                            or without a line (database view of the Drawing Check)
          picklists       — data: {name?} e.g. Equipment_Types, Instrument_Types
          sheet_rowids    — rowids of one sheet by class. data: {sheet}

        Sheet geometry (needs data.doc for a live dwg_assets, or data.inventory):
          audit_sheet     — diagonals, labels over lines/symbols, overlapping symbols, crossings,
                            glued parallel runs, equipment/bubble alignment, raw AutoCAD entities
          label_collisions — labels glued together or hiding a symbol
          open_ends       — process-line ends touching nothing (where off-page connectors are
                            missing), with the equipment each line leads to
          route           — orthogonal path from data.from to data.to avoiding symbols (and labels
                            unless include_labels=false). data: {from, to, clearance?, limits?}

        Renumbering plans (dry-run; apply with pid_native set_props sheet by sheet, pass1 then
        pass2, saving after each sheet):
          plan_valve_numbers     — data: {areas: {"<sheet>": area}, code?: "HA"}
          plan_line_numbers      — data: {sheet_order?, start?, width?, default_service?,
                                          default_size?, default_spec?}
          plan_instrument_loops  — data: {areas: {"<sheet>": area}, start?}
        """
        data = dict(data or {})
        limit = int(data.get("limit", 200))
        sheet = data.get("sheet")

        if operation in ("audit_sheet", "label_collisions", "open_ends", "route"):
            inv = await _inventory(data)
            if operation == "audit_sheet":
                res = geometry.audit(inv, await _relations(data))
            elif operation == "label_collisions":
                res = geometry.label_collisions(inv)
            elif operation == "open_ends":
                res = geometry.open_ends(inv, await _relations(data))
            else:
                boxes = geometry.obstacles(inv, include_labels=data.get("include_labels", True))
                limits = tuple(data.get("limits") or geometry.extents(inv))
                res = routing.route(tuple(data["from"]), tuple(data["to"]), boxes, limits,
                                    float(data.get("clearance", routing.CLEARANCE)))
            return _json({"ok": True, "operation": operation, "result": _trim(res, limit)})

        project = await asyncio.to_thread(_project, data)
        if operation == "summary":
            res = dcf.summary(project)
        elif operation == "duplicate_tags":
            res = dcf.duplicate_tags(project, sheet)
        elif operation == "orphans":
            res = dcf.orphans(project, sheet)
        elif operation == "line_groups":
            res = dcf.line_groups(project, sheet)
        elif operation == "control_loops":
            res = dcf.control_loops(project, sheet)
        elif operation == "connectivity":
            res = dcf.connectivity(project, sheet)
        elif operation == "picklists":
            res = dcf.picklists(project, data.get("name"))
        elif operation == "sheet_rowids":
            res = dcf.sheet_rowids(project, data["sheet"])
        elif operation == "plan_valve_numbers":
            res = numbering.plan_valve_numbers(project, data["areas"], data.get("code", "HA"))
        elif operation == "plan_line_numbers":
            res = numbering.plan_line_numbers(project, data.get("sheet_order"),
                                              int(data.get("start", 1)), int(data.get("width", 3)),
                                              data.get("default_service"), data.get("default_size"),
                                              data.get("default_spec"))
        elif operation == "plan_instrument_loops":
            res = numbering.plan_instrument_loops(project, data["areas"], int(data.get("start", 1)))
        else:
            return _json({"ok": False, "error": f"unknown operation {operation!r}"})
        return _json({"ok": True, "operation": operation, "project": os.fspath(project),
                      "result": _trim(res, limit)})
