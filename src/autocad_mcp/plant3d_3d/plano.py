"""Run a whole 3D layout plan in one go (no LLM round trip per object).

Workflow: gather the layout context (approved drawing, patent, inspiration photos, P&ID),
write a plan JSON (mm, z = 0 at grade), run ``plant3d-3d run plan.json``. The script calls
the plugin directly; the LLM only writes and reviews the plan.

Plan keys (all optional except ``documento``; see examples/plano_coluna_ilhas.json):
  documento         part of the drawing name (the .dwg must be open in Plant 3D)
  unidade_desenho   "in" (Imperial project, default) or "mm"
  estrutura         sapatas, perfil, postes, vigas, pisos (z, ret, aberturas), escadas,
                    marinheiros, guarda_corpos
  equipamentos      tag, tipo (coluna | vaso_vertical | tanque | horizontal | bomba | bomba_inline | forno),
                    pos, D, altura/L, saia, rot, bocais
  ilhas             column platforms as native trims (EQ_ACC_PLATFORM), one every <= 3 m
  tubos             spec, dn, pontos (orthogonal polyline), servico -> layer Pipe-<servico>
  cores             {"tubulacao": "NBR6493", "estrutura": "tutorial" | "NBR7195"}
  salvar            true
"""
from __future__ import annotations

import json
import math
import time

from . import ipc, normas

STEPS = ("estrutura", "equipamentos", "ilhas", "tubos", "liga", "cores", "salvar")

# Platform trim strings copied from platforms made in the GUI (Imperial project)
MEMBER = ";;AISC;C;C4x4.5;ASTM;A242;;0"
LADDER = "2'-1\";2'-11\";3'-9\";10\";5';2';1';5\";3'-9\";1;Pipe;PIPE2STD;Pipe;PIPE3/4STD;0\";0\";0;Ladder @1"


def cage(start_ft: float = 3.0) -> str:
    """CageSetting; field 5 = height where the cage starts above the ladder foot.
    The default 7'-6" is longer than a 3 m flight, so the cage only shows above the platform."""
    ft = int(start_ft)
    inch = round((start_ft - ft) * 12)
    return f"1;1'-2\";3'-9\";3'-9\";{ft}'-{inch}\";1\";5';2\";1/4\";+ cage -@1-@2"


class Plano:
    def __init__(self, plano: dict, log=print):
        self.p = plano
        self.log = log
        self.doc = plano.get("documento")
        self.k = 1 / 25.4 if plano.get("unidade_desenho", "in") == "in" else 1.0
        self.handles: dict[str, str] = {}

    # -- helpers
    def q(self, v: float) -> float:
        return round(v * self.k, 3)

    def P(self, p) -> list:
        return [self.q(p[0]), self.q(p[1]), self.q(p[2] if len(p) > 2 else 0)]

    def call(self, op, prm=None, timeout=900):
        return ipc.call(op, prm or {}, doc=self.doc, timeout=timeout)

    def cmd(self, args, layer=None, timeout=120):
        prm = {"args": args}
        if layer:
            prm["layer"] = layer
        return self.call("command", prm, timeout=timeout)

    def layer_rgb(self, name, rgb):
        self.cmd(["_.-LAYER", "_M", name, "_C", "_T", "%d,%d,%d" % tuple(rgb), name, ""], timeout=60)

    # -- steps
    def estrutura(self):
        e = self.p.get("estrutura") or {}
        perfil = e.get("perfil", "W8x40")
        fs = [{"pos": self.P(s), "w": 36, "l": 36, "d": 24, "layer": "Footing"} for s in e.get("sapatas", [])]
        if fs:
            self.log("sapatas", self.call("footings", {"items": fs}).get("ok"))
        ms = [{"type": "W", "size": perfil, "a": self.P([x, y, z0]), "b": self.P([x, y, z1]), "layer": "Structural Members"}
              for x, y, z0, z1 in e.get("postes", [])]
        dz = 4.125 + 1.25 if self.k < 1 else (4.125 + 1.25) * 25.4   # top flange just under the grating
        ms += [{"type": "W", "size": perfil, "a": [*self.P(a)[:2], self.P(a)[2] - dz], "b": [*self.P(b)[:2], self.P(b)[2] - dz],
                "layer": "Structural Members"} for a, b in e.get("vigas", [])]
        for i in range(0, len(ms), 60):
            r = self.call("members", {"items": ms[i:i + 60]})
            self.log("perfis", r.get("ok"), r.get("errors", [])[:3])
        for piso in e.get("pisos", []):
            for a, b, c, d in retangulos(*piso["ret"], piso.get("aberturas", [])):
                pts = [[self.q(a), self.q(b)], [self.q(c), self.q(b)], [self.q(c), self.q(d)], [self.q(a), self.q(d)]]
                r = self.call("gratings", {"items": [{"pts": pts, "z": 0, "mode": "ecs", "t": 1.25, "layer": "Platform"}]})
                # ecs mode with z != 0 loses the elevation on Link(): create at 0 and MOVE up
                h = (r.get("handles") or [None])[0]
                if h and piso["z"]:
                    self.cmd(["_.MOVE", {"h": h}, "", [0, 0, 0], [0, 0, self.q(piso["z"])]], timeout=60)
        for s in e.get("escadas", []):
            self.cmd(["_.PLANTSTEELSTAIR", self.P(s["de"]), self.P(s["ate"]), ""], layer="Stairs")
        for m in e.get("marinheiros", []):
            x, y, z0 = m["de"]
            fx, fy = m.get("face", [1, 0])
            # 3rd point = clearance direction (pass 1, not the distance)
            self.cmd(["_.PLANTSTEELLADDER", self.P([x, y, z0]), self.P([x, y, m["ate_z"]]),
                      [self.q(x) + fx, self.q(y) + fy, self.q(z0)]], layer="Ladder")
        for a, b in e.get("guarda_corpos", []):
            self.cmd(["_.PLANTSTEELRAILING", self.P(a), self.P(b), ""], layer="Railing")

    def equipamentos(self):
        its = [equip_item(e, self.q) for e in self.p.get("equipamentos", [])]
        for i in range(0, len(its), 10):
            for it, r in zip(its[i:i + 10], self.call("eq_create", {"items": its[i:i + 10]})):
                if r.get("error"):
                    self.log("ERRO", it["tag"], r["error"])
                else:
                    self.handles[it["tag"]] = r["h"]
        self.log("equipamentos", len(self.handles), "de", len(its))

    def ilhas(self):
        for il in self.p.get("ilhas", []):
            tag = il["tag"]
            h = il.get("handle") or self.handles.get(tag)
            if not h:
                self.log("ilhas: sem handle para", tag)
                continue
            cats = self.call("eq_cats", {"h": h})["cats"]
            add = ilhas_trim(cats, il, self.k)
            r = self.call("eq_trim", {"h": h, "remove": ["EQ_ACC_PLATFORM"], "add": add}, timeout=300)
            self.log(tag, len(add), "ilhas", r.get("miss"))

    def tubos(self):
        for t in self.p.get("tubos", []):
            lay = "Pipe-" + t.get("servico", "P")
            r = self.call("command", {"args": comando_tubo(t, self.q), "layer": lay}, timeout=240)
            self.log("tubo", t.get("tag", ""), len(r.get("created", [])), "pecas")

    def liga(self):
        """Pipe ends drawn on a nozzle port are NOT connected (the 'drop' marker): connect them."""
        self.log("liga", self.call("liga", {"tol": 0.05 if self.k < 1 else 1.0}, timeout=600))

    def cores(self):
        c = self.p.get("cores") or {}
        if c.get("tubulacao", "NBR6493") == "NBR6493":
            for s in {t.get("servico", "P") for t in self.p.get("tubos", [])} | set(c.get("servicos", [])):
                self.layer_rgb("Pipe-" + s, normas.cor_servico(s))
        for nome, rgb in (normas.TUTORIAL if c.get("estrutura", "tutorial") == "tutorial" else normas.NBR7195).items():
            self.layer_rgb(nome, rgb)

    def salvar(self):
        if self.p.get("salvar", True):
            self.log("save", self.call("save", {}, timeout=300))

    def run(self, steps=STEPS):
        for s in steps:
            t0 = time.time()
            self.log("==", s)
            getattr(self, s)()
            self.log("   %.0f s" % (time.time() - t0))
        return self.handles


# ---------------------------------------------------------------- pure functions (tested without AutoCAD)
def retangulos(x0, y0, x1, y1, buracos):
    """Floor rectangle minus openings -> rectangles that cover the rest."""
    bs = [(max(x0, a), max(y0, b), min(x1, c), min(y1, d)) for a, b, c, d, *_ in buracos]
    bs = [b for b in bs if b[0] < b[2] and b[1] < b[3]]
    xs = sorted({x0, x1} | {b[0] for b in bs} | {b[2] for b in bs})
    ys = sorted({y0, y1} | {b[1] for b in bs} | {b[3] for b in bs})
    out = []
    for j in range(len(ys) - 1):
        for i in range(len(xs) - 1):
            cx, cy = (xs[i] + xs[i + 1]) / 2, (ys[j] + ys[j + 1]) / 2
            if not any(b[0] < cx < b[2] and b[1] < cy < b[3] for b in bs):
                out.append((xs[i], ys[j], xs[i + 1], ys[j + 1]))
    return out


def cotas_ilhas(z_piso: float, z_topo: float, passo: float = 3000) -> list:
    """Platforms every <= passo from the floor to the top platform (inclusive)."""
    n = max(1, math.ceil((z_topo - z_piso) / passo - 1e-9))
    return [round(z_piso + (z_topo - z_piso) * (k + 1) / n) for k in range(n)]


def ilhas_trim(cats: list, il: dict, k: float = 1 / 25.4) -> list:
    """EQ_ACC_PLATFORM trims for one column: 360 deg ring, ladder through the ring, cage
    protecting the climb, each flight turned ``giro`` deg from the one below (zig-zag)."""
    q = lambda v: round(v * k, 3)
    cyl = next(c for c in cats if c["Name"] == "EQCYLINDER")
    D = float(next(p["Value"] for p in cyl["parameters"] if p["Name"] == "D"))
    sk = next((c for c in cats if c["Name"] == "EQ_ACC_SKIRT"), None)
    z0 = float(next(p["Value"] for p in sk["parameters"] if p["Name"] == "H")) / k if sk else 0.0
    cotas = il.get("cotas") or cotas_ilhas(il.get("piso_base", 0), il["topo"], il.get("passo", 3000))
    base, giro = il.get("angulo_base", 0), il.get("giro", 40)
    larg, folga = il.get("largura", 1300), il.get("folga_escada", 800)
    zant, add = il.get("piso_base", 0), []
    for n, z in enumerate(sorted(cotas)):
        a = base + giro * ((n + 1) // 2) * (1 if n % 2 else -1)       # 0, +g, -g, +2g ...
        add.append({"key": "EQ_ACC_PLATFORM", "at": cyl["i"] + 1, "params": {
            "UPDOWN_T": 0, "A1": a + 45, "A2": 0, "A4": 45, "NoS": 2,      # A2 = 0 -> full 360 ring
            "G": q(100), "W": q(larg), "W1": q(larg), "H": q(z - z0), "D": D,
            "UPDOWN_LD": 0, "UPDOWN_LAT": il.get("alinhamento", 2),        # 0 Vessel, 1 Platform Right, 2 Platform Left
            "A3": a, "G1": q(folga), "O": 20, "H1": q(z - zant),
            "MemberSetting": MEMBER, "LadderSetting": LADDER, "CageSetting": cage(il.get("gaiola_inicio_pes", 3))}})
        zant = z
    return add


def comando_tubo(t: dict, q) -> list:
    """PLANTPIPEADD args for an orthogonal polyline. PLANTPIPEADD projects typed points on the
    routing plane: a vertical run must be entered as _E <absolute elevation>."""
    pts = t["pontos"]
    args = ["_.PLANTPIPEADD", "_SP", t.get("spec", "CS300"), "_S", t.get("dn", '2"'), [q(v) for v in pts[0]]]
    z = pts[0][2]
    for p in pts[1:]:
        if abs(p[2] - z) > 0.5:
            args += ["_E", "%.4f" % q(p[2])]
            z = p[2]
        else:
            args.append([q(v) for v in p])
    return args + [""]


def _saia(D, H):
    return {"add": "EQ_ACC_SKIRT", "params": {"H": H, "D0": D, "D": D, "D1": D, "D2": D + 8, "D3": D + 8, "H1": 4}}


def equip_item(e: dict, q) -> dict:
    """Plan equipment -> eq_create item (Plant 3D equipment types)."""
    x, y = e["pos"][:2]
    z = e["pos"][2] if len(e["pos"]) > 2 else 0
    it = {"tag": e["tag"], "layer": e.get("layer", "Equipment")}
    t = e["tipo"]
    if t in ("coluna", "vaso_vertical", "tanque"):
        D, H, sa = e["D"], e["altura"], e.get("saia", 0)
        cats = [{"params": {"D": q(D)}}, {"params": {"D": q(D), "H": q(H)}}, {"params": {"D": q(D)}}]
        if sa:
            cats.append(_saia(q(D), q(sa)))
        it.update(type="TANK-V" if t == "tanque" else "VESSEL-V", pos=[q(x), q(y), q(z + sa)], cats=cats)
    elif t == "horizontal":
        D, L = e["D"], e["L"]
        zc = z or D
        Hc = max(L - D * 0.5, D)
        sela = {"H": q(zc), "L": round(0.2 * q(Hc), 2), "L3": round(0.6 * q(Hc), 2), "L1": round(0.8 * q(D), 2),
                "L2": round(0.8 * q(D), 2), "W": round(max(2.0, 0.12 * q(D)), 2), "W1": round(max(3.0, 0.2 * q(D)), 2),
                "W2": round(max(3.0, 0.2 * q(D)), 2)}
        it.update(type="VESSEL-H", pos=[q(x), q(y), q(zc)], rot=math.radians(e.get("rot", 0)),
                  cats=[{"params": {"D": q(D)}}, {"params": {"D": q(D), "H": q(Hc)}}, {"params": {"D": q(D)}},
                        {"add": "EQ_ACC_SADDLE", "at": 2, "params": sela}])
    elif t == "bomba":
        it.update(type="CAPS1a", pos=[q(x), q(y), q(z)], rot=math.radians(e.get("rot", 0)))
    elif t == "bomba_inline":
        it.update(type="CAPI1a", pos=[q(x), q(y), q(z)], rot=math.radians(e.get("rot", 0)))
    elif t == "forno":
        it.update(type="HEATER-CYL", pos=[q(x), q(y), q(z)])
    else:
        raise ValueError(f"{e['tag']}: tipo desconhecido {t!r}")
    if e.get("bocais"):
        it["nozzles"] = [_bocal(b, q) for b in e["bocais"]]
    return it


def _bocal(b: dict, q) -> dict:
    """loc: topo | fundo | radial (H from the insertion point, A deg from +X)."""
    loc = {"topo": 0, "fundo": 1, "radial": 2}[b.get("loc", "radial")]
    prm = {"R": 0, "L": 6} if loc < 2 else {"H": q(b["H"]), "A": b.get("A", 0), "L": 6}
    return {"loc": loc, "params": prm, "nd": b.get("nd", 2), "name": b["nome"]}


def carrega(path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)
