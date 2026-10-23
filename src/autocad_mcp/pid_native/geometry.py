"""Sheet checks on the payload of the plugin's `dwg_assets` command.

`dwg_assets` returns {"drawing", "assets": [...], "lines": [...]}: P&ID assets
with rowid/class_name/tag/style/handle/position/rotation/min/max, P&ID line
segments with vertices, and every other model-space entity as class
"(<.NET type>)" with layer and extents (text blocks, title block, raw lines).

What makes a sheet look messy, roughly in the order the eye catches it:
diagonal segments, labels over lines or symbols, overlapping symbols, line
crossings, lines running glued in parallel, equipment at too many heights.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

PROCESS_LINE_CLASSES = {"Primary", "Secondary", "NewPrimary", "Major", "Minor"}
IGNORED_ASSETS = {"FlowArrow", "AssumedNozzle"}
RAW_GEOMETRY = {"(Line)", "(Polyline)", "(Circle)", "(Arc)", "(Polyline2d)", "(Spline)", "(Ellipse)"}
LABEL_TYPES = {"(BlockReference)", "(MText)", "(DBText)"}
EQUIPMENT_HINTS = ("Pump", "Tank", "Vessel", "TEMA", "Exchanger", "Compressor", "Blower",
                   "Furnace", "Column", "Drum", "Reactor", "Agitator", "Filter")
# drawn over their parent by design (nozzle on equipment, actuator on valve, agitator in a vessel)
ATTACHED_HINTS = ("Nozzle", "Diaphragm", "Piston", "Solenoid", "Motor", "Actuator", "Agitator",
                  "Positioner", "Handwheel", "Hydraulic")


def _box(item):
    mn, mx = item.get("min"), item.get("max")
    if not (mn and mx):
        return None
    return (mn[0], mn[1], mx[0], mx[1])


def _frame_limit(inv: dict) -> tuple[float, float]:
    """Boxes larger than ~60% of the drawing extents are title block / frame."""
    xs, ys = [], []
    for a in inv.get("assets", []) + inv.get("lines", []):
        b = _box(a)
        if b:
            xs += [b[0], b[2]]
            ys += [b[1], b[3]]
    if not xs:
        return (1e9, 1e9)
    return (0.6 * (max(xs) - min(xs)), 0.6 * (max(ys) - min(ys)))


def split(inv: dict) -> dict:
    """Classify the inventory into symbols, labels, raw geometry and segments."""
    fw, fh = _frame_limit(inv)
    symbols, labels, raw = [], [], []
    for a in inv.get("assets", []):
        b = _box(a)
        if b is None or a.get("class_name") in IGNORED_ASSETS:
            continue
        if (b[2] - b[0]) > fw and (b[3] - b[1]) > fh:
            continue  # frame / title block
        cls = a.get("class_name") or ""
        item = {"box": b, "tag": a.get("tag") or "", "class": cls,
                "handle": a.get("handle"), "rowid": a.get("rowid"), "layer": a.get("layer")}
        if cls.startswith("("):
            if cls in RAW_GEOMETRY:
                raw.append(item)
            elif cls in LABEL_TYPES:
                # judge a label by its texts when the plugin measured them: the block's
                # extents reach back to the insertion point on the symbol, and a valve
                # label's tag (above) and size (below) together straddle the valve
                texts = [tuple(t) for t in a.get("texts") or [] if len(t) == 4]
                if texts:
                    item["box"] = (min(t[0] for t in texts), min(t[1] for t in texts),
                                   max(t[2] for t in texts), max(t[3] for t in texts))
                    item["text_box"] = True
                item["texts"] = texts or [b]
                item["block"] = a.get("block")
                labels.append(item)
        else:
            symbols.append(item)
    segments = []
    for ln in inv.get("lines", []):
        vs = ln.get("vertices") or []
        for k in range(len(vs) - 1):
            segments.append({"p": (vs[k][0], vs[k][1]), "q": (vs[k + 1][0], vs[k + 1][1]),
                             "rowid": ln.get("rowid"), "class": ln.get("class_name"),
                             "handle": ln.get("handle")})
    return {"symbols": symbols, "labels": labels, "raw": raw, "segments": segments}


def _overlap(a, b, gap=0.0):
    return not (a[2] + gap < b[0] or b[2] + gap < a[0] or a[3] + gap < b[1] or b[3] + gap < a[1])


def _penetration(a, b):
    return (min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1]))


def _inside(x, y, b):
    return b[0] <= x <= b[2] and b[1] <= y <= b[3]


def _anchor(label, symbols):
    """The symbol a label was inserted on, for a label known only by its block extents
    (the symbol's centre lies inside the label's box): that overlap is by construction."""
    if label.get("text_box"):
        return None
    b = label["box"]
    for y in symbols:
        if _inside((y["box"][0] + y["box"][2]) / 2, (y["box"][1] + y["box"][3]) / 2, b):
            return y
    return None


def _attached(a, b, owner):
    """A pair drawn one over the other by design. `owner` ({child rowid: parent rowid},
    from the project database) decides when known; the class name decides otherwise."""
    ra, rb = a.get("rowid"), b.get("rowid")
    if ra is not None and rb is not None:
        if owner.get(ra) == rb or owner.get(rb) == ra:
            return True
        # parts of the same parent (an agitator through its vessel's top nozzle);
        # two nozzles on top of each other are still a fault
        both_nozzles = a["class"].endswith("Nozzle") and b["class"].endswith("Nozzle")
        if owner.get(ra) is not None and owner.get(ra) == owner.get(rb) and not both_nozzles:
            return True
    return any(any(h in x["class"] for h in ATTACHED_HINTS) and x.get("rowid") not in owner
               for x in (a, b))


def _seg_box_distance(p, q, b):
    n = max(2, int(math.hypot(q[0] - p[0], q[1] - p[1]) / 0.03))
    best = 1e9
    for t in range(n + 1):
        x = p[0] + (q[0] - p[0]) * t / n
        y = p[1] + (q[1] - p[1]) * t / n
        dx = max(b[0] - x, 0, x - b[2])
        dy = max(b[1] - y, 0, y - b[3])
        best = min(best, math.hypot(dx, dy))
        if best == 0:
            break
    return best


def _near(p, q, b, tol):
    """Segment within `tol` of a box (cheap reject on the segment's extents first)."""
    if min(p[0], q[0]) > b[2] + tol or max(p[0], q[0]) < b[0] - tol or \
       min(p[1], q[1]) > b[3] + tol or max(p[1], q[1]) < b[1] - tol:
        return False
    return _seg_box_distance(p, q, b) < tol


def _crosses(s, t):
    def orient(ax, ay, bx, by, cx, cy):
        return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    p, q, r, u = s["p"], s["q"], t["p"], t["q"]
    d1 = orient(*p, *q, *r)
    d2 = orient(*p, *q, *u)
    d3 = orient(*r, *u, *p)
    d4 = orient(*r, *u, *q)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _quant(v, g=0.0625):
    return round(round(v / g) * g, 4)


def audit(inv: dict, relations: dict | None = None, parallel_gap: float = 0.12,
          parallel_min_overlap: float = 0.5, examples: int = 8) -> dict:
    """Score how organized a sheet is (lower counts are better).

    Not counted as overlaps: a nozzle on its equipment, an actuator on its valve, an
    agitator in its vessel (`relations` from relations_from_dcf() names the parents).
    Labels are judged text by text when the plugin measured them. A label known only by
    its block extents and inserted on a symbol cannot be judged against lines (the line
    runs through its insertion point); it is counted apart as `labels_not_measurable`.
    """
    owner = (relations or {}).get("owner") or {}
    s = split(inv)
    symbols, labels, segments = s["symbols"], s["labels"], s["segments"]
    diagonal = [g for g in segments
                if abs(g["p"][0] - g["q"][0]) > 1e-4 and abs(g["p"][1] - g["q"][1]) > 1e-4]
    over_line, over_symbol, unmeasured = [], [], 0
    for lb in labels:
        anchor = _anchor(lb, symbols)
        if anchor is not None:
            unmeasured += 1
        elif any(_near(g["p"], g["q"], t, 0.01) for t in lb["texts"] for g in segments):
            over_line.append(lb)
        if any(_overlap(t, y["box"]) for t in lb["texts"] for y in symbols if y is not anchor):
            over_symbol.append(lb)
    sym_overlaps = [(symbols[i]["tag"] or symbols[i]["class"], symbols[j]["tag"] or symbols[j]["class"])
                    for i in range(len(symbols)) for j in range(i + 1, len(symbols))
                    if _overlap(symbols[i]["box"], symbols[j]["box"])
                    and not _attached(symbols[i], symbols[j], owner)]
    crossings = 0
    parallel = 0
    for i in range(len(segments)):
        a = segments[i]
        hor_a = abs(a["p"][1] - a["q"][1]) < 1e-4
        for j in range(i + 1, len(segments)):
            b = segments[j]
            if a["rowid"] == b["rowid"]:
                continue
            if _crosses(a, b):
                crossings += 1
            hor_b = abs(b["p"][1] - b["q"][1]) < 1e-4
            if hor_a != hor_b:
                continue
            if hor_a:
                lo = max(min(a["p"][0], a["q"][0]), min(b["p"][0], b["q"][0]))
                hi = min(max(a["p"][0], a["q"][0]), max(b["p"][0], b["q"][0]))
                if abs(a["p"][1] - b["p"][1]) < parallel_gap and hi - lo > parallel_min_overlap:
                    parallel += 1
            else:
                lo = max(min(a["p"][1], a["q"][1]), min(b["p"][1], b["q"][1]))
                hi = min(max(a["p"][1], a["q"][1]), max(b["p"][1], b["q"][1]))
                if abs(a["p"][0] - b["p"][0]) < parallel_gap and hi - lo > parallel_min_overlap:
                    parallel += 1
    equipment = [y for y in symbols if any(h in y["class"] for h in EQUIPMENT_HINTS)]
    bubbles = [y for y in symbols if "Instrument" in y["class"] or "DCS" in y["class"]
               or "PLC" in y["class"]]
    eq_y = Counter(_quant((y["box"][1] + y["box"][3]) / 2) for y in equipment)
    bub_y = Counter(_quant((y["box"][1] + y["box"][3]) / 2) for y in bubbles)
    return {
        "drawing": inv.get("drawing"),
        "counts": {"symbols": len(symbols), "labels": len(labels), "segments": len(segments),
                   "raw_autocad_entities": len(s["raw"]),
                   "labels_measured_by_text": sum(1 for lb in labels if lb.get("text_box")),
                   "labels_not_measurable": unmeasured},
        "diagonal_segments": len(diagonal),
        "labels_over_lines": len(over_line),
        "labels_over_symbols": len(over_symbol),
        "overlapping_symbols": len(sym_overlaps),
        "line_crossings": crossings,
        "glued_parallel_runs": parallel,
        "equipment_heights": {"items": len(equipment), "distinct_heights": len(eq_y),
                              "most_used": eq_y.most_common(5)},
        "instrument_bubble_heights": {"items": len(bubbles), "distinct_heights": len(bub_y),
                                      "most_used": bub_y.most_common(5)},
        "examples": {
            "diagonal": [{"rowid": g["rowid"], "from": g["p"], "to": g["q"]} for g in diagonal[:examples]],
            "overlapping_symbols": sym_overlaps[:examples],
            "raw_entities": [{"class": r["class"], "handle": r["handle"], "layer": r["layer"]}
                             for r in s["raw"][:examples]],
        },
        "note": ("raw AutoCAD entities (lines, polylines, circles drawn outside the P&ID API) "
                 "are reported by the Plant 3D Validation when the project enables AutoCAD-object checks"),
    }


def label_collisions(inv: dict, gap: float = 0.06, cover_fraction: float = 0.25,
                     limit: int = 50) -> dict:
    """Labels glued to each other ("HA-309HA-319") and labels hiding a symbol."""
    s = split(inv)
    labels, symbols = s["labels"], s["symbols"]
    pairs = []
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            hits = [_penetration(ta, tb) for ta in labels[i]["texts"] for tb in labels[j]["texts"]]
            hits = [h for h in hits if h[0] > -gap and h[1] > -gap]
            if hits:
                dx, dy = max(hits, key=lambda h: min(h))
                pairs.append({"a": labels[i]["handle"], "b": labels[j]["handle"],
                              "overlap": [round(dx, 3), round(dy, 3)]})
    covering = []
    for lb in labels:
        anchor = _anchor(lb, symbols)
        for y in symbols:
            if y is anchor:
                continue
            for t in lb["texts"]:
                area_t = (t[2] - t[0]) * (t[3] - t[1]) or 1e-9
                dx, dy = _penetration(t, y["box"])
                if dx > 0.02 and dy > 0.02 and dx * dy > cover_fraction * area_t:
                    covering.append({"label": lb["handle"], "symbol": y["tag"] or y["class"],
                                     "covered_fraction_of_label": round(dx * dy / area_t, 2)})
                    break
    pairs.sort(key=lambda p: -(p["overlap"][0] * p["overlap"][1]))
    return {"drawing": inv.get("drawing"), "glued_label_pairs": len(pairs),
            "labels_covering_symbols": len(covering),
            "pairs": pairs[:limit], "covering": covering[:limit]}


def open_ends(inv: dict, relations: dict | None = None, symbol_tolerance: float = 0.12,
              joint_tolerance: float = 0.06) -> dict:
    """Process-line ends that touch neither a symbol nor another line.

    Those are where off-page connectors are missing. If `relations` is given
    (from dcf-derived adjacency: {"links": {rowid: [rowid...]}, "tags": {...},
    "owner": {nozzle: equipment}, "classes": {...}}), each end also says which
    equipment the line leads to, to name the connector.
    """
    s = split(inv)
    boxes = [y for y in s["symbols"]]
    lines = [ln for ln in inv.get("lines", [])
             if ln.get("class_name") in PROCESS_LINE_CLASSES and ln.get("vertices")]
    vertices = [(v[0], v[1], ln.get("rowid")) for ln in lines for v in ln["vertices"]]

    def on_symbol(p):
        for y in boxes:
            b = y["box"]
            if b[0] - symbol_tolerance <= p[0] <= b[2] + symbol_tolerance and \
               b[1] - symbol_tolerance <= p[1] <= b[3] + symbol_tolerance:
                return y["tag"] or y["class"]
        return None

    def on_line(p, me):
        for x, y, rid in vertices:
            if rid != me and abs(x - p[0]) < joint_tolerance and abs(y - p[1]) < joint_tolerance:
                return rid
        return None

    def leads_to(rowid, depth=4):
        if not relations:
            return []
        links, tags = relations.get("links", {}), relations.get("tags", {})
        owner, classes = relations.get("owner", {}), relations.get("classes", {})
        seen, stack, found = {rowid}, [(rowid, 0)], set()
        while stack:
            r, d = stack.pop()
            for z in links.get(r, []):
                target = owner.get(z, z)
                tag, cls = tags.get(target), classes.get(target, "")
                if tag and not cls.endswith("Valve") and "Instrument" not in cls and "DCS" not in cls:
                    found.add(tag)
                if d < depth and z not in seen:
                    seen.add(z)
                    stack.append((z, d + 1))
        return sorted(found)

    out = []
    for ln in lines:
        vs = ln["vertices"]
        for end, p in (("start", vs[0]), ("end", vs[-1])):
            if on_symbol(p) or on_line(p, ln.get("rowid")):
                continue
            out.append({"rowid": ln.get("rowid"), "handle": ln.get("handle"),
                        "class": ln.get("class_name"), "end": end,
                        "at": [round(p[0], 4), round(p[1], 4)],
                        "leads_to": leads_to(ln.get("rowid"))})
    out.sort(key=lambda z: (-z["at"][1], z["at"][0]))
    return {"drawing": inv.get("drawing"), "open_ends": len(out), "ends": out}


def relations_from_dcf(con) -> dict:
    """Adjacency used by open_ends() and audit(): who is linked to whom, tags, and the
    parent of each owned item ({child: parent}: nozzle -> equipment, actuator -> valve)."""
    from autocad_mcp.pid_native.dcf import _rows

    groups = defaultdict(list)
    for relid, rowid, kind in _rows(con, "select RELID, ROWID, RelationshipTypeName "
                                         "from PnPRowRelations"):
        groups[(relid, kind)].append(rowid)
    links = defaultdict(list)
    for (relid, kind), ids in groups.items():
        if kind in ("LineStartAsset", "LineEndAsset", "LineNozzle", "LineOffPageConnector",
                    "LineInlineAsset"):
            for a in ids:
                links[a].extend(b for b in ids if b != a)
    # PnPRowRelations does not say which side is the parent; the relationship tables do
    owner = {}
    for table, parent, child in (("AssetOwnership", "Owner", "Owned"),
                                 ("AssetNonEngineeringRelationship", "Asset", "NonEngineering")):
        for p, c in _rows(con, f'select "{parent}", "{child}" from "{table}"'):
            owner[c] = p
    tags = {}
    for table in ("Equipment", "Instrumentation", "HandValves"):
        for pid, tag in _rows(con, f'select PnPID, Tag from "{table}"'):
            tags[pid] = tag
    classes = dict(_rows(con, "select RowId, RowClassName from PnPDataLinks"))
    return {"links": dict(links), "owner": owner, "tags": tags, "classes": classes}


def obstacles(inv: dict, include_labels: bool = True) -> list[tuple]:
    """Boxes a new line must not cross: symbols (and labels, if asked)."""
    s = split(inv)
    boxes = [y["box"] for y in s["symbols"]]
    if include_labels:
        boxes += [t for lb in s["labels"] for t in lb["texts"]]
    return boxes


def extents(inv: dict, margin: float = 0.2) -> tuple:
    """Drawing extents from the frame/title block if present, else from the objects."""
    xs, ys = [], []
    for a in inv.get("assets", []) + inv.get("lines", []):
        b = _box(a)
        if b:
            xs += [b[0], b[2]]
            ys += [b[1], b[3]]
    if not xs:
        return (0.0, 0.0, 34.0, 22.0)
    return (min(xs) + margin, min(ys) + margin, max(xs) - margin, max(ys) - margin)
