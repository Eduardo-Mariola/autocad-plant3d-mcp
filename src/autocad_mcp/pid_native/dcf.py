"""Read-only queries on a Plant 3D P&ID database (ProcessPower.dcf, SQLite).

Nothing here needs AutoCAD. The database is opened with mode=ro, so it is safe
to run while the project is open (Plant 3D writes the .dcf live).

Facts this module relies on (checked on real projects):
  - PnPDataLinks maps every object row (RowId) to its drawing (DwgId -> PnPDrawings).
  - Relations live in PnPRowRelations (ROWID, RELID, RelationshipTypeName); the
    segment <-> line group link is 'PipeLineGroupRelationship', not AssetOwnership.
  - Tags are composite: Equipment = Type-Number, Instrumentation =
    Area-Type-LoopNumber, HandValves = Code-Number, PipeLineGroup = LineNumber.
    A trailing '?' means the tag is not in PnPTagRegistry (unregistered, not
    necessarily duplicated); a '?' in the middle is an empty component.
  - Signal lines (electrical, pneumatic...) are rows of SignalLines; process
    segments are rows of PipeLines.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

TAGGED_TABLES = ("Equipment", "Instrumentation", "HandValves", "Nozzles", "PipeLineGroup")
IGNORED_FOR_ORPHANS = {"Annotation", "FlowArrow"}


# ---------------------------------------------------------------- access

def resolve_dcf(project: str) -> Path:
    """Accept a project folder (with ProcessPower.dcf) or the .dcf file itself."""
    p = Path(project)
    if p.is_dir():
        p = p / "ProcessPower.dcf"
    if not p.is_file():
        raise FileNotFoundError(f"ProcessPower.dcf not found: {p}")
    return p


def connect(project: str) -> sqlite3.Connection:
    uri = resolve_dcf(project).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = None
    return con


def _rows(con: sqlite3.Connection, sql: str, args: tuple = ()) -> list:
    try:
        return list(con.execute(sql, args))
    except sqlite3.OperationalError:
        return []


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    return bool(_rows(con, "select 1 from sqlite_master where type='table' and name=?", (name,)))


class _Index:
    """Lookups every query needs: sheet of a row, class of a row, sheet names."""

    def __init__(self, con: sqlite3.Connection):
        self.sheet_name = {pid: str(name) for pid, name in
                           _rows(con, 'select PnPID, "Dwg Name" from PnPDrawings')}
        self.row_dwg = {}
        self.row_class = {}
        self.row_handle = {}
        for rid, dwg, cls, h in _rows(con, "select RowId, DwgId, RowClassName, DwgHandleLow "
                                           "from PnPDataLinks"):
            self.row_dwg[rid] = dwg
            self.row_class[rid] = cls
            self.row_handle[rid] = h

    def sheet(self, rowid) -> str | None:
        return self.sheet_name.get(self.row_dwg.get(rowid))


def _group_sheets(con: sqlite3.Connection, ix: _Index) -> dict:
    """Line groups have no geometry: their sheet is the sheet of their segments."""
    rel = defaultdict(list)
    for relid, rowid in _rows(con, "select RELID, ROWID from PnPRowRelations "
                                   "where RelationshipTypeName='PipeLineGroupRelationship'"):
        rel[relid].append(rowid)
    groups = {p for (p,) in _rows(con, "select PnPID from PipeLineGroup")}
    out = {}
    for ids in rel.values():
        gs = [i for i in ids if i in groups]
        segs = [i for i in ids if i not in groups and ix.sheet(i)]
        for g in gs:
            if segs and g not in out:
                out[g] = ix.sheet(segs[0])
    return out


def _match_sheet(name: str | None, wanted: str | None) -> bool:
    """Substring match that does not let 'VC1' select 'VC10' or 'VC11'."""
    if wanted is None:
        return True
    if name is None:
        return False
    return re.search(re.escape(wanted) + r"(?!\d)", name, re.I) is not None


def _handle_hex(h) -> str | None:
    if h is None:
        return None
    try:
        return format(int(h) & 0xFFFFFFFF, "X")
    except (TypeError, ValueError):
        return str(h)


# ---------------------------------------------------------------- queries

def summary(project: str) -> dict:
    """Objects per sheet and class family, annotations, line groups."""
    con = connect(project)
    try:
        ix = _Index(con)
        per = defaultdict(Counter)
        for rid, cls in ix.row_class.items():
            per[ix.sheet(rid) or "?"][cls] += 1
        sheets = []
        for name in sorted(per):
            c = per[name]
            sheets.append({"sheet": name, "objects": sum(c.values()),
                           "annotations": c.get("Annotation", 0),
                           "top_classes": c.most_common(8)})
        return {"dcf": str(resolve_dcf(project)), "sheets": sheets,
                "drawings": sorted(ix.sheet_name.values())}
    finally:
        con.close()


def duplicate_tags(project: str, sheet: str | None = None) -> dict:
    """Repeated tags per tagged table, and tags with '?' (unregistered/incomplete)."""
    con = connect(project)
    try:
        ix = _Index(con)
        group_sheet = _group_sheets(con, ix)
        out = {}
        flagged = []
        for table in TAGGED_TABLES:
            if not _table_exists(con, table):
                continue
            by_tag = defaultdict(list)
            sql = (f"select PnPID, coalesce(nullif(LineNumber, ''), Tag) from \"{table}\""
                   if table == "PipeLineGroup" else f'select PnPID, Tag from "{table}"')
            for pid, tag in _rows(con, sql):
                name = group_sheet.get(pid) if table == "PipeLineGroup" else ix.sheet(pid)
                if name is None or not _match_sheet(name, sheet):
                    continue  # rows without a drawing are leftovers of deleted objects
                t = str(tag or "")
                if "?" in t:
                    flagged.append({"table": table, "rowid": pid, "tag": t, "sheet": name,
                                    "kind": "unregistered" if t.endswith("?") else "incomplete"})
                if t:
                    by_tag[t].append({"rowid": pid, "sheet": name})
            dups = {t: v for t, v in by_tag.items() if len(v) > 1}
            out[table] = {"objects": sum(len(v) for v in by_tag.values()),
                          "duplicated_tags": len(dups),
                          "duplicates": dict(sorted(dups.items()))}
        return {"tables": out, "question_mark_tags": flagged}
    finally:
        con.close()


def orphans(project: str, sheet: str | None = None) -> dict:
    """P&ID objects that take part in no relation at all (candidates for lost objects)."""
    con = connect(project)
    try:
        ix = _Index(con)
        related = {r[0] for r in _rows(con, "select distinct ROWID from PnPRowRelations")}
        tags = {}
        for table in ("Instrumentation", "Equipment", "HandValves", "PipeLineGroup"):
            for pid, tag in _rows(con, f'select PnPID, Tag from "{table}"'):
                tags[pid] = tag
        per = defaultdict(list)
        for rid, cls in ix.row_class.items():
            name = ix.sheet(rid)
            if cls in IGNORED_FOR_ORPHANS or rid in related or not _match_sheet(name, sheet):
                continue
            per[name or "?"].append({"rowid": rid, "class": cls, "tag": tags.get(rid),
                                     "handle": _handle_hex(ix.row_handle.get(rid))})
        return {"total": sum(len(v) for v in per.values()),
                "by_sheet": {k: per[k] for k in sorted(per)}}
    finally:
        con.close()


def line_groups(project: str, sheet: str | None = None) -> dict:
    """Line list from the P&ID: every PipeLineGroup with its segments and data gaps."""
    con = connect(project)
    try:
        ix = _Index(con)
        seg = {p: {"tag": str(t or ""), "size": str(s or ""), "spec": str(sp or "")}
               for p, t, s, sp in _rows(con, "select PnPID, Tag, Size, Spec from PipeLines")}
        groups = {p: {"rowid": p, "tag": str(t or ""), "line_number": str(n or ""),
                      "service": str(sv or ""), "nominal_size": str(ns or ""),
                      "nominal_spec": str(nsp or ""), "segments": []}
                  for p, t, n, sv, ns, nsp in _rows(
                      con, "select PnPID, Tag, LineNumber, Service, NominalSize, NominalSpec "
                           "from PipeLineGroup")}
        rel = defaultdict(list)
        for relid, rowid in _rows(con, "select RELID, ROWID from PnPRowRelations "
                                       "where RelationshipTypeName='PipeLineGroupRelationship'"):
            rel[relid].append(rowid)
        for ids in rel.values():
            segs = [i for i in ids if i in seg]
            for g in (i for i in ids if i in groups):
                groups[g]["segments"].extend(segs)
        rows, orphaned = [], 0
        per_sheet = defaultdict(Counter)
        for g in groups.values():
            name = ix.sheet(g["rowid"]) or (ix.sheet(g["segments"][0]) if g["segments"] else None)
            if not g["segments"]:
                orphaned += 1  # holds its number in PnPTagRegistry but cannot be edited
                continue
            if not _match_sheet(name, sheet):
                continue
            g["sheet"] = name
            g["segments_without_size_or_spec"] = [s for s in g["segments"]
                                                  if not seg[s]["size"] or not seg[s]["spec"]]
            sizes = sorted({seg[s]["size"] for s in g["segments"] if seg[s]["size"]})
            specs = sorted({seg[s]["spec"] for s in g["segments"] if seg[s]["spec"]})
            g["sizes"], g["specs"] = sizes, specs
            rows.append(g)
            c = per_sheet[name]
            c["groups"] += 1
            c["without_service"] += int(not g["service"])
            c["without_number"] += int(not g["line_number"])
            c["segments"] += len(g["segments"])
            c["segments_without_size_or_spec"] += len(g["segments_without_size_or_spec"])
        rows.sort(key=lambda r: (r["sheet"] or "", r["line_number"]))
        return {"groups": rows, "per_sheet": {k: dict(v) for k, v in sorted(per_sheet.items())},
                "orphan_groups": orphaned,
                "note": ("orphan groups lost all their segments: they keep their number in "
                         "PnPTagRegistry (a new group reusing it shows '?') and cannot be edited "
                         "through the API")}
    finally:
        con.close()


def control_loops(project: str, sheet: str | None = None) -> dict:
    """Control loops = instruments joined by the same network of signal lines.

    Union-find over SignalLines using their start/end/inline assets. Networks
    whose members disagree on LoopNumber or Area are flagged with
    consistent=False: either the numbering is off, or it is a cascade/override
    that legitimately joins two loops — review, do not renumber blindly.
    """
    con = connect(project)
    try:
        ix = _Index(con)
        instr = {}
        for pid, tag, area, typ, loop in _rows(
                con, "select PnPID, Tag, Area, Type, LoopNumber from Instrumentation"):
            name = ix.sheet(pid)
            if name is None or not _match_sheet(name, sheet):
                continue
            instr[pid] = {"rowid": pid, "tag": tag, "area": area, "type": typ,
                          "loop_number": loop, "sheet": name, "class": ix.row_class.get(pid)}
        signals = {r[0] for r in _rows(con, "select PnPID from SignalLines")}
        touches = defaultdict(set)
        for table in ("LineStartAsset", "LineEndAsset", "LineInlineAsset"):
            for line, asset in _rows(con, f'select Line, Asset from "{table}"'):
                if line in signals:
                    touches[line].add(asset)
        parent = {p: p for p in instr}

        def root(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for line, assets in touches.items():
            members = [a for a in assets if a in instr]
            for other in members[1:]:
                ra, rb = root(members[0]), root(other)
                if ra != rb:
                    parent[rb] = ra
        comps = defaultdict(list)
        for p in instr:
            comps[root(p)].append(instr[p])
        loops, isolated = [], []
        for members in comps.values():
            if len(members) == 1:
                isolated.append(members[0])
                continue
            members.sort(key=lambda m: str(m["tag"]))
            numbers = sorted({str(m["loop_number"] or "") for m in members})
            areas = sorted({str(m["area"] or "") for m in members})
            loops.append({"sheet": members[0]["sheet"], "size": len(members),
                          "loop_numbers": numbers, "areas": areas,
                          "consistent": len(numbers) == 1 and len(areas) == 1,
                          "members": [{k: m[k] for k in ("rowid", "tag", "type", "class",
                                                         "area", "loop_number")}
                                      for m in members]})
        loops.sort(key=lambda l: (l["sheet"] or "", l["loop_numbers"]))
        return {"loops": loops, "isolated_instruments": isolated,
                "mixed_numbering": sum(1 for l in loops if not l["consistent"]),
                "note": "mixed numbering is either an error or a cascade/override joining two loops"}
    finally:
        con.close()


def connectivity(project: str, sheet: str | None = None) -> dict:
    """Database view of the Drawing Check: process segments with a free end
    (DrawingErrorLineNotTerminated) and off-page connectors without a pair or a line."""
    con = connect(project)
    try:
        ix = _Index(con)
        segs = [p for (p,) in _rows(con, "select PnPID from PipeLines")]
        start, end = Counter(), Counter()
        for (line,) in _rows(con, "select Line from LineStartAsset"):
            start[line] += 1
        for (line,) in _rows(con, "select Line from LineEndAsset"):
            end[line] += 1
        extra = Counter()  # nozzle / off-page / line-line links do not say which end
        for table, col in (("LineNozzle", "Line"), ("LineOffPageConnector", "Line")):
            for (line,) in _rows(con, f'select "{col}" from "{table}"'):
                extra[line] += 1
        for table in ("LineStartLine", "LineEndLine"):
            for l1, l2 in _rows(con, f'select Line1, Line2 from "{table}"'):
                extra[l1] += 1
                extra[l2] += 1
        per = defaultdict(lambda: {"segments": 0, "both_ends": 0, "free_start": [], "free_end": [],
                                   "offpage": 0, "offpage_unpaired": [], "offpage_without_line": []})
        for s in segs:
            name = ix.sheet(s)
            if name is None or not _match_sheet(name, sheet):
                continue
            r = per[name]
            r["segments"] += 1
            has_s, has_e, more = bool(start[s]), bool(end[s]), extra[s]
            if not has_s and more:
                has_s, more = True, more - 1
            if not has_e and more:
                has_e = True
            if not has_s:
                r["free_start"].append(s)
            if not has_e:
                r["free_end"].append(s)
            r["both_ends"] += int(has_s and has_e)
        paired = set()
        for a, b in _rows(con, "select Connector1, Connector2 from ConnectorsRelationship"):
            paired.update((a, b))
        with_line = {o for (o,) in _rows(con, "select OffPageConnector from LineOffPageConnector")}
        for (opc,) in _rows(con, "select PnPID from OffPageConnector"):
            name = ix.sheet(opc)
            if name is None or not _match_sheet(name, sheet):
                continue
            r = per[name]
            r["offpage"] += 1
            if opc not in paired:
                r["offpage_unpaired"].append(opc)
            if opc not in with_line:
                r["offpage_without_line"].append(opc)
        return {"by_sheet": {k: per[k] for k in sorted(per)},
                "note": ("pairing off-page connectors and linking a line to a connector "
                         "are interface work in Plant 3D 2027 (OffPageConnectionManager."
                         "Connect returns eNotImplementedYet for most pairs)")}
    finally:
        con.close()


def picklists(project: str, name: str | None = None) -> dict:
    """List picklists, or the values of one (e.g. Equipment_Types, Instrument_Types).
    Picklists are not enforced on write, but tags outside them are a smell."""
    con = connect(project)
    try:
        if not name:
            return {"picklists": [r[0] for r in _rows(
                con, "select PicklistName from PnPPicklists order by 1")]}
        vals = _rows(con, "select v.PicklistValue, v.PicklistValueDescription from PnPPicklistValues v "
                          "join PnPPicklists p on p.PnPID = v.PicklistId where p.PicklistName = ? "
                          "order by 1", (name,))
        return {"picklist": name, "values": [{"value": v, "description": d} for v, d in vals]}
    finally:
        con.close()


def sheet_rowids(project: str, sheet: str) -> dict:
    """Rows of one sheet by class (handy before planning edits)."""
    con = connect(project)
    try:
        ix = _Index(con)
        by_class = defaultdict(list)
        for rid, cls in ix.row_class.items():
            if _match_sheet(ix.sheet(rid), sheet):
                by_class[cls].append(rid)
        return {"sheet": sheet, "classes": {k: sorted(v) for k, v in sorted(by_class.items())}}
    finally:
        con.close()
