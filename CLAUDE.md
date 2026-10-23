# CLAUDE.md — AutoCAD Plant 3D MCP (native P&ID)

MCP server that drives AutoCAD Plant 3D through a .NET plugin (`MCPPLANTDISPATCH`, JSON files in
`C:/temp`) and reads the project databases (`.dcf`, SQLite) directly. Native P&ID work lives in
`src/autocad_mcp/pid_native/` and is exposed as the tools `pid_native` and `pid_qa`.

Read [docs/pid-native.md](docs/pid-native.md) before touching a P&ID. The rules that cost the most
when forgotten:

- **Target the drawing.** Every `pid_native` call takes `data.doc` (part of the drawing name). The
  plugin runs in the document that received the command; writing with another sheet active
  reports success and persists nothing.
- **Native objects only.** Never draw P&ID content with plain AutoCAD geometry (LISP, COM lines,
  ezdxf): validation flags it and it carries no connectivity.
- **Order of assembly:** equipment → off-page connectors → process lines → inline components →
  instrument bubbles → signal lines → tags → labels.
- **Connections:** a line end must be exactly on the component outline or a nozzle (distance
  0.000); the adder never links line to line (use a tee); `... No PID Style` symbols never connect.
- **Properties:** owning sheet targeted, `save` always (a property-only change does not dirty the
  DWG), and a real change of value — write a temporary value, then the final one.
- **Do not move or scale symbols outside the API**; erase and re-insert instead.
- **Small batches, frequent saves.** AutoCAD can crash in long batches; the `.dcf` is written live
  and the `.dwg` only on save. Back up both together before editing a project.
- Keep the Plant 3D window maximized: a minimized window rejects COM calls.

## Layout

```
src/autocad_mcp/pid_native/  ipc (plugin calls per drawing), session (start/NETLOAD/dialogs),
                             dcf (ProcessPower.dcf queries), geometry (sheet audit),
                             routing (orthogonal router), numbering (renumbering plans), tools (MCP)
src/autocad_mcp/server.py    all MCP tools
src/autocad_mcp/plant3d_query.py  read-only 3D-piping queries (Piping.dcf)
plant3d-plugin/src/          C# plugin: PidOps, OpcOps, UtilOps, AnnotOps, DispatchCommand
tests/pid_native/            tests on a synthetic ProcessPower.dcf (no AutoCAD needed)
```

## Build and test

```bash
uv sync --extra dev
uv run pytest tests/pid_native
cd plant3d-plugin && dotnet build -c Release     # AutoCAD 2027 / .NET 10
```

The plugin DLL is locked while AutoCAD is open: quit AutoCAD (`pid_native quit`) before rebuilding.
