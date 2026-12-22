# 3D model: plan first, then one script (`plant3d_3d`, `plant3d-3d`)

The 3D side of Plant 3D (steel, equipment, column platforms, pipes) is driven by the **Bz3d**
plugin (`bz3d-plugin/`). The LLM does the judgment work once: read the layout context (approved
plot plan, patent drawings, photos, P&ID), write a plan JSON, review it. Then a script runs the
whole plan against AutoCAD with no LLM round trip per object.

```powershell
cd bz3d-plugin; dotnet build -c Release -p:Ver=20   # Bz3d_v20.dll, command BZ3D_V20
uv run plant3d-3d start                            # launch Plant 3D + NETLOAD (click "Load Once" yourself)
uv run plant3d-3d check examples\plano_coluna_ilhas.json
uv run plant3d-3d run   examples\plano_coluna_ilhas.json
```

From the MCP: `plant3d_3d(operation="run", data={"plano": "C:/.../plano.json"})`.

Every NETLOAD of a new version opens *Security - Unsigned Executable File*. The user must click
it, so never automate that click. The command name follows the version (`BZ3D_V<n>`). That lets
a new build load without closing AutoCAD. Set `BZ3D_VER` to the version that is loaded.

## Plan file

Units are mm and z = 0 is grade. See `examples/plano_coluna_ilhas.json`. Steps run in this order:

| Step | What it does |
|---|---|
| `estrutura` | footings, W columns/beams (top flange under the grating), gratings with openings, stairs, caged ladders, railings |
| `equipamentos` | `coluna` / `vaso_vertical` / `tanque` (with skirt), `horizontal` (saddles), `bomba`, `bomba_inline`, `forno`, nozzles top/bottom/radial |
| `ilhas` | column platforms as native **trim** (`EQ_ACC_PLATFORM`), see below |
| `tubos` | orthogonal polylines through `PLANTPIPEADD`, layer `Pipe-<service>` |
| `liga` | connects pipe ends lying on nozzle ports (removes the "drop" marker) |
| `cores` | NBR 6493 on the pipe layers, tutorial or NBR 7195 palette on the steel layers |
| `salvar` | save (the .dwg is written only on save) |

Run single steps with `plant3d-3d run plano.json ilhas salvar`.

## Column platforms every <= 3 m (trim, not floors)

`ilhas` adds real *Add Trim > Platform* trims to the column. They are not floors drawn around
it. The parameters below come from a column built by hand in the GUI:

- `A2 = 0`: a full 360° ring. The ladder passes through the ring, so no railing blocks the exit.
- `UPDOWN_LAT`: 0 = Vessel, 1 = Platform Right, 2 = Platform Left. The default is 2.
- `G1`: distance from the ladder to the shell. With 800 mm the rungs sit at R+800, outside the
  railing of the floor opening.
- `W = W1 = 1300 mm`: the ring is wide enough for the ladder to cross it.
- Each flight is turned from the one below in a zig-zag: 0, +40, −40, +80… (`giro`). No ladder
  stands right over another.
- **The cage is `CageSetting`, not `LadderSetting`.** Field 5 is the height where the cage
  starts. The default 7'-6" is longer than a 3 m flight, so the cage only showed up *above* the
  platform. 3'-0" makes it protect the climb.
- Platform heights come from `cotas_ilhas(piso, topo, passo)`. Or give `cotas` explicitly.

Shortcut for an existing column: `plant3d-3d ilhas T-101 --handle 1A2B --piso 3000 --topo 21000`.

## Connecting pipes to nozzles (the "drop" marker)

- A pipe end typed exactly on the flange face is **not** connected. The equipment connection
  port sits 35–50 mm behind the face. Read it with `op ports` and end the route there.
- `_nea` on a nozzle at the *start* of `PLANTPIPEADD` locks the first segment to the nozzle axis.
  Every later point is then projected wrongly. Draw by coordinates, then run `liga`.
- Erasing a pipe leaves a stale connection on the nozzle. `liga` drops stale connections and
  connects the coincident ports (`ConnectionManager.CanConnect/Connect`, tolerance 0.05 in).
- In `PLANTPIPEADD`, a vertical run must be entered as `_E <elevation>`, not as a 3D point.

## Colors

- Pipes follow **ABNT NBR 6493** by fluid, as referenced by NR-26:
  - aluminum: flammables and light organics;
  - orange: chemicals and acids;
  - green: water;
  - white: steam;
  - light gray: vacuum;
  - blue: air;
  - yellow: gases;
  - red: fire water.
- `normas.SERVICO` maps line service codes to these colors.
- No standard covers equipment colors; use the company spec (e.g. Petrobras N-1219).
- Steel: NBR 7195 gives yellow (caution) for railings and ladders. `tutorial` keeps green floors
  and magenta stairs.

## Layout rules used when writing a plan

- Pipes run on grade sleepers (pipe axis ≈ 600 mm) in bundles at 300 mm. Risers are clipped to
  the columns, 300–900 mm off the shell, and go up through the floor openings.
- No long horizontal runs in the air, and no crossing through steel. Keep 2.1 m of headroom over
  walkways.
- Sources: PIP PNE00003, ASME B31.3, Petrobras N-1673, NR-12/NR-13. See
  `normas.REGRAS`.

## Plugin ops (`plant3d-3d op <op> '{json}'`)

| Group | Ops |
|---|---|
| Drawing and entities | `ping`, `list`, `count`, `props`, `layers`, `set_layer`, `erase`, `erase_layer`, `save`, `command` (any command, prompts fed in order) |
| Steel | `members`, `footings`, `gratings`, `solids`, `polylines`, `catalog` |
| Equipment | `eq_types`, `eq_info`, `eq_create`, `eq_cats`, `eq_def`, `eq_trim`, `noz_catalog`, `noz_part`, `prim_info` |
| Piping | `ports`, `conexoes`, `liga` |
