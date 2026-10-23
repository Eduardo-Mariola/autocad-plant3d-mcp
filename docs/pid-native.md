# Native P&ID in AutoCAD Plant 3D — field guide

Everything here was learned building and auditing the P&IDs of a real student plant design
(11 sheets, about 2,400 engineering items) and comparing them with finished projects from previous
years. It is what `pid_native` and `pid_qa` encode; read it before driving a sheet by API.

## 1. Use native objects only

Plain AutoCAD geometry (COM/ActiveX lines, ezdxf, LISP) does not work for a Plant 3D P&ID:

- the project's Validation reports raw AutoCAD lines, polylines, circles and blocks as errors when
  `PnIdPart.xml` enables AutoCAD-object checks;
- non-terminating lines, apparent connections, flow direction and off-page checks all rely on
  connectivity stored in `ProcessPower.dcf`, which only exists for native objects.

The plugin creates objects with `Autodesk.ProcessPower.PnIDObjects` (`PnIDmgd.dll`):
`AssetAdder.Add(point, rotation, styleName, scale)`, `AssetAdder.AddControlValve`,
`LineSegmentAdder.Add(points, styleName, lineGroupId)` with `CreateConnections`, `CreateNozzle`,
`MergeLines`, and `LineGroupManager` for line groups.

Toolchain: AutoCAD/Plant 3D 2027 runs on .NET 10 — a plugin built for `net8.0-windows` fails with
CS1705. Build with `net10.0-windows` (2026 uses .NET 8).

## 2. Order of assembly of a sheet

Building out of order produces a sheet that *looks* right and fails validation.

1. **equipment**
2. **off-page connectors**
3. **process lines** — ends exactly on connection points
4. **inline components** (valves, orifice plates, control valves) placed **on** the existing line
5. **instrument bubbles**
6. **signal lines**
7. tags, then labels

`LineSegmentAdder` with `CreateConnections = true` links a line to what exists **at its ends**
but does not split at a component already sitting in its path. Placing the component after the
line makes it a `LineInlineAsset` of that segment — the correct result.

## 3. Connecting lines

Measured on 240 connected line ends of a sheet drawn by hand:

| End position | Result |
|---|---|
| exactly on the component outline (distance 0.000) | connects |
| 0.13 inside the box | does **not** connect |
| 0.0025 outside the box | does **not** connect |
| exactly on a nozzle | connects |

- Imported equipment may come with **no nozzles**. With the end on the outline and
  `CreateNozzle = true` (`add_line` option `nozzle`), Plant 3D creates the nozzle.
- The adder **never connects line to line**. A branch needs a real tee (the reference sheets use
  three-way valves as tees). Two stubs meeting in a straight line are one line with a corner:
  merge them before redrawing.
- Do not erase and redraw a line that already owns a nozzle: it orphans the nozzle and has crashed
  AutoCAD. Redraw only lines that are completely loose.
- An `add` can fail **and still leave the line** in the drawing; re-read the sheet (`dwg_assets`)
  before "recovering", or you create duplicates.
- `... No PID Style` symbols (for example *Closed Drain No PID*) are drawing-only: they never enter
  `EngineeringItems`, so no line can ever connect to them.

### Connection points (read with `asset_info`)

| Symbol | Insertion point | Connection points |
|---|---|---|
| Off Page Connector | left end, not the center | both ends; length 1.6875, drawn outwards |
| instrument bubble | center | 4 points on radius 0.25 (left/top/right/bottom) |
| hand valve | center | ±0.125 along the pipe axis (scale 0.25) |
| orifice plate | center | rotation 0 is already horizontal |
| tank / vessel | lower-left corner | none — Plant 3D connects by geometry |

A signal line trimmed at exactly 0.25 from a bubble center touches the outline **and** registers
the connection; at 0.33 it stays 0.08 away and does not.

### Never move symbols outside the API

Moving a symbol with MOVE/grips, or scaling it through `XScaleFactor` over COM, moves the geometry
and leaves the connection points behind: lines drawn to it afterwards never connect. Of 16
instruments on one sheet, every one left in place connected and every one moved (even 0.062)
failed. To relocate, erase and re-insert with `add_asset`, then re-tag.

## 4. Styles

`AssetAdder.Add` needs the exact style name. The full catalog is not in `PnIdPart.xml` nor in the
`.dcf`; it is in:

```
C:\Program Files\Autodesk\AutoCAD 2027\PLNT3D\UserDataCache\en-US\Support\ToolPalette\AcPpAssetToolCatalog.atc
```

```bash
grep -o '<StyleName Value="[^"]*"' AcPpAssetToolCatalog.atc | sed 's/.*Value="//;s/"$//' | sort -u
```

About 1,090 styles; those without prefix are the PIP set, the others `DIN`, `ISO`, `ISA`, `JIS`.
Only the family of the project's `ProjectStandardType` loads automatically — other families answer
`Unknown Style`. There is no cooling tower in PIP (use *Open Top Tank* as basin + *Centrifugal
Blower* as fans).

- Rotation is in **radians**. `AddControlValve` ignores rotation: rotate afterwards over COM.
- PIP sizes at scale 1: *Vessel* 2.25 × 7.50 vertical (inserted at the base, centered in x — for a
  horizontal drum use rotation -π/2 and scale ≈ 0.3); *Horizontal Centrifugal Pump* 1.25 × 0.88;
  *Double Pipe Exchanger* 2.75 × 1.25; *Open Top Tank* 2.75 × 1.75; *Furnace* 1.75 × 3.75.
- A new drawing must be registered in the project (`add_drawing`, wrapping
  `PnPProjectManager.AddPnPDrawingFile`); otherwise its objects never reach `ProcessPower.dcf`.

## 5. Tags and properties

Tags are composite:

| Table | Tag |
|---|---|
| Equipment | `Type`-`Number` |
| Instrumentation | `Area`-`Type`-`LoopNumber` |
| HandValves | `Code`-`Number` |
| PipeLineGroup | `LineNumber` |

A trailing `?` means the tag is **not in `PnPTagRegistry`** (unregistered, not necessarily
duplicated); a `?` in the middle is an empty component. Writing the value again *with a real
change* registers it and the `?` disappears.

`SetProperties` (`set_props`) **reports success even when nothing persists**. Three rules, all needed:

1. The drawing that owns the row must be the open, targeted one (`doc`). Line groups have no
   geometry: their sheet is the sheet of their segments.
2. Only `Save` flushes to the `.dcf`, and a property-only change does not dirty the DWG — call
   `save` unconditionally.
3. The value must really change for labels and bubbles to redraw: write a temporary value first
   (suffix `Z` on free-text fields — `Number`, `LoopNumber`, `LineNumber`), then the final one.
   `Type` and `Area` are picklist fields and take no suffix.

`pid_qa plan_*` operations return exactly this: `pass1` (temporary) and `pass2` (final), grouped by
sheet. Renumbering in two passes also avoids transient duplicates while numbers move into ranges
still in use.

- **Orphan line groups** (a group that lost all its segments) leave `PnPDataLinks`, cannot be
  edited by any sheet, and keep holding their number in the registry: a new group reusing the
  number shows `?`. Use another number, or edit the `.dcf` with AutoCAD closed.
- Picklists (`Equipment_Types`, `Instrument_Types`) are not enforced on write, but tags outside
  them are a smell. Some classes (for example *Desuperheater*, reducers) have no tag fields at all:
  `set_props` answers success and writes nothing — check `PRAGMA table_info(<Class>)` first.

## 6. Labels

The ribbon's `PIDANNOTATE` annotates one object per real click, in model space only. Labels can
still be created by automation:

| Block | Inserted at | Attribute | Text height |
|---|---|---|---|
| `Valve Label_block` | exactly the valve position (offset 0,0) | `#(TargetObject.Tag)`, `#(TargetObject.Size)` | 0.10 |
| `Equipment Tag_block` | text starts at the insertion point | `#(Equipment.Tag)` | 0.16 |
| `Pipeline Tag_block` | above the segment (+0.22) | `#(TargetObject.Tag)` | 0.10 |

A new sheet does not have these block definitions: `clone_blocks` copies them from a sheet that
does; `add_annotation` creates the block reference with its attributes and attaches it to the asset.
Limitation: such a label is drawn and correct but is **not** a native annotation
(`IsPnIDAnnotation = false`) — it will not follow a later tag change. Instrument bubbles draw their
own tag and need no label.

## 7. Off-page connectors

Place them where process lines leave the sheet (`pid_qa open_ends` lists those ends and the
equipment each line leads to). Pairing connectors across sheets
(`OffPageConnectionManager.Connect`) returns `eNotImplementedYet` for most pairs in Plant 3D 2027,
and linking a line to a connector (`LineOffPageConnector`) is interface work too.

## 8. A delivery standard that reads well

What the finished, well-reviewed projects had in common:

- **One sheet per control volume**: feed and storage, reactor, one sheet per column, separator,
  product collection, hot utilities, cold utilities.
- **Area = sheet number**, used everywhere: instruments `<area>-<type>-<loop>` (for example
  `3-TIC-6`), hand valves in a hundred-block per sheet (`HA-301`, `HA-302`…), line groups in a
  contiguous block per sheet.
- **Loop number comes from the signal graph**: instruments joined by signal lines share it.
- **Line tag** `Size-Spec-Service-Number`, for example `1/2"-SS 316L Sch40-P-176`, with a small
  set of services (process `P`, cooling water supply/return `CWS`/`CWR`, steam `LS`, condensate
  `SC`, drain `DR`, …) and size/spec defaults per service.
- **Line numbers follow the geometry** inside a sheet (start top-left, walk to the nearest
  neighbor) so that pipe *n* sits next to pipe *n+1*.
- Everything **orthogonal**; equipment on few heights; bubbles aligned; labels never over lines or
  symbols; signal lines never through symbols (crossing pipes is normal).

`pid_qa audit_sheet` measures most of this. It does not count what is drawn over its parent by
design: a nozzle on its equipment, an actuator on its valve, an agitator in its vessel (the
project database names the parents: `AssetOwnership` and `AssetNonEngineeringRelationship`).
Labels are judged text by text (`dwg_assets` reports one box per attribute): a valve label block
reaches back to its insertion point on the valve, and its tag (above) and size (below) together
straddle the valve and its line. Measured this way, what remains is real — typically the size text
of a three-way valve sitting on the branch that leaves its bottom port.

## 9. Keeping AutoCAD alive

- Start order: dialog watcher → `acad.exe /product PLNT3D` → wait `IsQuiescent` → open a drawing →
  `FILEDIA 0`, `NETLOAD`, `FILEDIA 1` → only then plugin commands (`pid_native start` does it).
- Blocking dialogs that never show up in a log: *Security – Unsigned Executable File* (NETLOAD),
  *Drawing Recovery*, *AutoCAD Plant 3D Error Report* (no button: `WM_CLOSE`), *Error Aborting*.
- A **minimized** Plant 3D window rejects COM calls (`-2147418111`); maximize it first.
- `Documents.Open` on a drawing that is already open creates a second copy and both fail on Save
  (`-2145320861`). Reuse the open one.
- A command waiting for input blocks COM; three real ESC keystrokes free it.
- The `.dcf` is written live, the `.dwg` only on save: a crash leaves them disagreeing. **Save every
  small batch** (4–8 items), back up `.dwg` and `.dcf` **together**, and write idempotent scripts
  that read the current state and only do what is missing.
- Drawings open on the layout tab (`TILEMODE 0`): no click selects model objects until
  `TILEMODE 1`.
- Real command names live in `PnP.cuix` (a zip of XML): `VALIDATE`, `VALIDATESUMMARY`,
  `VALIDATECONFIG`, `PLANTDWGCHECKER`, `PIDANNOTATE`, `PIDTAG`, `PLANTPIDLINELIST`.

## 10. From scripts to tools

These tools consolidate about 150 one-off scripts written while drafting the project. The
sheet-specific ones (building one particular sheet) became the patterns above; the reusable ones
became operations:

| Scripts | Now |
|---|---|
| IPC driver with document targeting, robust COM | `pid_native` (every operation takes `doc`) |
| start / NETLOAD / quit / dialog watcher | `pid_native start`, `netload`, `quit`, `dismiss_dialogs` |
| duplicate tags, unregistered tags | `pid_qa duplicate_tags` |
| objects without relations | `pid_qa orphans` |
| line list from groups and segments | `pid_qa line_groups` |
| control loops from signal lines | `pid_qa control_loops` |
| connectivity check (Drawing Check from the database) | `pid_qa connectivity` |
| sheet audit, label collisions | `pid_qa audit_sheet`, `label_collisions` |
| open line ends and where they lead | `pid_qa open_ends` |
| orthogonal router (straight, L, Z, grid with elbow cost) | `pid_qa route` |
| valve / line / instrument renumbering plans | `pid_qa plan_valve_numbers`, `plan_line_numbers`, `plan_instrument_loops` |
