"""Renumbering plans for a P&ID project. Plans only: nothing is written here.

Each plan returns `items` in the format of the plugin's set_props command
([{"rowid", "props": {...}}]), grouped by sheet, because writing has rules:
  - the sheet that owns the row must be the open, targeted drawing
    (line groups belong to the sheet of their segments);
  - only Save flushes to the .dcf, and a property-only change does not dirty
    the DWG, so Save must be called unconditionally;
  - the value must really change for labels and bubbles to redraw.
Hence `two_pass`: pass 1 writes a temporary value (suffix "Z" on free-text
fields such as Number, LoopNumber, LineNumber), pass 2 the final one. It also
avoids transient duplicates while numbers move into ranges still in use.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from autocad_mcp.pid_native import dcf as _dcf

TEMP_SUFFIX = "Z"


def _natural(s):
    """Sort key that puts 'VC2' before 'VC10'."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s or "")]


def _area_for(sheet: str | None, area_by_sheet: dict) -> int | str | None:
    """Area of a sheet; the longest matching key wins and 'VC1' never matches 'VC10'."""
    if not sheet:
        return None
    hits = [k for k in area_by_sheet if _dcf._match_sheet(sheet, k)]
    return area_by_sheet[max(hits, key=len)] if hits else None


def _two_pass(items: list[dict], fields: tuple[str, ...]) -> dict:
    temp = []
    for it in items:
        props = {k: (str(v) + TEMP_SUFFIX if k in fields else v) for k, v in it["props"].items()}
        temp.append({"rowid": it["rowid"], "sheet": it.get("sheet"), "props": props})
    return {"pass1": temp, "pass2": items}


def _by_sheet(items: list[dict]) -> dict:
    out = defaultdict(list)
    for it in items:
        out[it.get("sheet") or "?"].append({"rowid": it["rowid"], "props": it["props"]})
    return dict(out)


def plan_valve_numbers(project: str, area_by_sheet: dict, code: str = "HA",
                       two_pass: bool = True) -> dict:
    """One hundred-block per sheet for hand valves: area 3 -> HA-301, HA-302...

    Valves keep their relative order (current number, then class, then rowid)."""
    con = _dcf.connect(project)
    try:
        ix = _dcf._Index(con)
        valves = _dcf._rows(con, "select PnPID, Tag, Code, Number from HandValves")
    finally:
        con.close()
    per = defaultdict(list)
    for pid, tag, c, num in valves:
        sheet = ix.sheet(pid)
        area = _area_for(sheet, area_by_sheet)
        if area is not None:
            per[(sheet, area)].append((pid, tag, c, num))
    items, ranges = [], []
    for (sheet, area), vs in sorted(per.items(), key=lambda kv: str(kv[0][1])):
        vs.sort(key=lambda v: (int(v[3]) if str(v[3] or "").isdigit() else 9999,
                               ix.row_class.get(v[0], ""), v[0]))
        for k, (pid, tag, c, num) in enumerate(vs, start=1):
            new = f"{area}{k:02d}"
            if str(num) != new or (c or "") != code:
                items.append({"rowid": pid, "sheet": sheet, "props": {"Code": code, "Number": new}})
        ranges.append({"sheet": sheet, "area": area, "valves": len(vs),
                       "first": f"{code}-{area}01", "last": f"{code}-{area}{len(vs):02d}"})
    final = {pid: f"{c or code}-{num}" for pid, _, c, num in valves}
    for it in items:
        final[it["rowid"]] = f"{it['props']['Code']}-{it['props']['Number']}"
    dups = [t for t, n in Counter(final.values()).items() if n > 1]
    plan = _two_pass(items, ("Number",)) if two_pass else {"pass2": items}
    return {"ranges": ranges, "changes": len(items), "duplicates_after": dups,
            "by_sheet": {k: _by_sheet(v) for k, v in plan.items()}}


def plan_line_numbers(project: str, sheet_order: list[str] | None = None, start: int = 1,
                      width: int = 3, default_service: str | None = None,
                      default_size: str | None = None, default_spec: str | None = None,
                      two_pass: bool = True) -> dict:
    """Contiguous line-number block per sheet, no gaps: 001..N across sheets.

    Inside a sheet the order of the current numbers is kept (so an arrangement
    already made by hand survives); groups without a number go to the end of
    their sheet's block. Optional defaults fill empty Service (group) and
    Size/Spec (segments)."""
    lg = _dcf.line_groups(project)
    groups = lg["groups"]
    per = defaultdict(list)
    for g in groups:
        per[g["sheet"]].append(g)
    present = sorted(per, key=_natural)
    sequence = []
    for token in sheet_order or []:
        for s in present:
            if s not in sequence and _dcf._match_sheet(s, token):
                sequence.append(s)
    sequence += [s for s in present if s not in sequence]
    items, ranges, n = [], [], start
    for sheet in sequence:
        gs = per.get(sheet) or []

        def key(g):
            m = re.match(r"^(\d+)", g["line_number"].strip())
            return (0, int(m.group(1))) if m else (1, g["rowid"])

        gs.sort(key=key)
        first = n
        for g in gs:
            props = {"LineNumber": f"{n:0{width}d}"}
            if default_service and not g["service"]:
                props["Service"] = default_service
            if props["LineNumber"] != g["line_number"] or "Service" in props:
                items.append({"rowid": g["rowid"], "sheet": sheet, "props": props})
            n += 1
        ranges.append({"sheet": sheet, "groups": len(gs), "from": f"{first:0{width}d}",
                       "to": f"{n - 1:0{width}d}"})
    seg_items = []
    if default_size or default_spec:
        con = _dcf.connect(project)
        try:
            seg = {p: (str(s or ""), str(sp or "")) for p, s, sp in
                   _dcf._rows(con, "select PnPID, Size, Spec from PipeLines")}
        finally:
            con.close()
        for g in groups:
            for s in g["segments"]:
                size, spec = seg.get(s, ("", ""))
                props = {}
                if default_size and not size:
                    props["Size"] = default_size
                if default_spec and not spec:
                    props["Spec"] = default_spec
                if props:
                    seg_items.append({"rowid": s, "sheet": g["sheet"], "props": props})
    plan = _two_pass(items, ("LineNumber",)) if two_pass else {"pass2": items}
    return {"ranges": ranges, "group_changes": len(items), "segment_changes": len(seg_items),
            "by_sheet": {k: _by_sheet(v) for k, v in plan.items()},
            "segments_by_sheet": _by_sheet(seg_items),
            "note": "line groups are written with their segments' sheet open"}


def plan_instrument_loops(project: str, area_by_sheet: dict, start: int = 1,
                          two_pass: bool = True) -> dict:
    """Area per sheet + one loop number per signal network, unique inside the area.

    Instruments joined by signal lines share the loop number (Area-Type-Loop);
    an instrument with no signal line gets its own number."""
    loops = _dcf.control_loops(project)
    nets = [l["members"] for l in loops["loops"]] + [[m] for m in loops["isolated_instruments"]]
    sheet_of = {}
    for l in loops["loops"]:
        for m in l["members"]:
            sheet_of[m["rowid"]] = l["sheet"]
    for m in loops["isolated_instruments"]:
        sheet_of[m["rowid"]] = m["sheet"]
    per_area = defaultdict(list)
    for net in nets:
        sheet = sheet_of.get(net[0]["rowid"])
        area = _area_for(sheet, area_by_sheet)
        if area is not None:
            per_area[area].append((sheet, net))
    items, summary = [], []
    for area, entries in sorted(per_area.items(), key=lambda kv: str(kv[0])):
        entries.sort(key=lambda e: (e[0] or "", min(str(m.get("tag") or "") for m in e[1])))
        for k, (sheet, net) in enumerate(entries, start=start):
            for m in net:
                if str(m.get("area") or "") == str(area) and str(m.get("loop_number") or "") == str(k):
                    continue
                items.append({"rowid": m["rowid"], "sheet": sheet,
                              "props": {"Area": str(area), "LoopNumber": str(k)}})
        summary.append({"area": area, "loops": len(entries),
                        "instruments": sum(len(n) for _, n in entries)})
    plan = _two_pass(items, ("LoopNumber",)) if two_pass else {"pass2": items}
    return {"areas": summary, "changes": len(items),
            "by_sheet": {k: _by_sheet(v) for k, v in plan.items()},
            "note": "Type is kept; Area and Type are picklist fields, so only LoopNumber gets the temporary suffix"}
