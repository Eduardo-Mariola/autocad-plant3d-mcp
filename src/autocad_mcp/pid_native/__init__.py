"""Native AutoCAD Plant 3D P&ID authoring and QA.

Everything here works on real Plant 3D P&ID objects (assets, line segments,
line groups, off-page connectors, annotations) through the PlantMcpDispatch
.NET plugin, or reads the project's P&ID database (ProcessPower.dcf) directly.
Plain AutoCAD geometry is never used for P&ID content: the Plant 3D validation
flags raw entities, and connectivity only exists for native objects.

Modules:
  ipc        plugin calls targeted at a given open drawing
  session    start Plant 3D, NETLOAD the plugin, dismiss blocking dialogs
  dcf        read-only queries on ProcessPower.dcf (tags, loops, lines, links)
  geometry   sheet checks on a dwg_assets payload (open ends, overlaps, labels)
  routing    orthogonal router for signal/process lines
  numbering  renumbering plans (dry-run lists of set_props items)
"""
