"""plant3d-3d: CLI for the Bz3d plugin. No LLM in the loop: the plan is a file, the run is a script.

  plant3d-3d start                       launch Plant 3D and NETLOAD the plugin (click 'Load Once')
  plant3d-3d check plano.json            validate the plan offline (no AutoCAD)
  plant3d-3d run plano.json [steps...]   run the plan (steps: estrutura equipamentos ilhas tubos liga cores salvar)
  plant3d-3d op <op> ['{json}'] [--doc NAME]   one plugin op (ping, list, eq_cats, eq_trim, ports, liga, save...)
  plant3d-3d ilhas TAG --handle H --topo 21000 [--piso 3000] [--passo 3000] [--giro 40] [--doc NAME]
  plant3d-3d cores [--servicos P,AC,CWS] [--doc NAME]
"""
from __future__ import annotations

import argparse
import json
import sys

from . import ipc, normas, plano


def _check(p: dict) -> list:
    erros = []
    if not p.get("documento"):
        erros.append("falta 'documento'")
    for e in p.get("equipamentos", []):
        try:
            plano.equip_item(e, lambda v: v)
        except (KeyError, ValueError) as x:
            erros.append(f"equipamento {e.get('tag')}: {x}")
    tags = {e["tag"] for e in p.get("equipamentos", [])}
    for il in p.get("ilhas", []):
        if il["tag"] not in tags and not il.get("handle"):
            erros.append(f"ilhas {il['tag']}: sem equipamento no plano nem 'handle'")
    for t in p.get("tubos", []):
        pts = t.get("pontos", [])
        if len(pts) < 2:
            erros.append(f"tubo {t.get('tag')}: menos de 2 pontos")
        for a, b in zip(pts, pts[1:]):
            if sum(abs(x - y) > 0.5 for x, y in zip(a, b)) > 1:
                erros.append(f"tubo {t.get('tag')}: trecho {a}->{b} nao e ortogonal")
    return erros


def main(argv=None):
    ap = argparse.ArgumentParser(prog="plant3d-3d", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start")
    c = sub.add_parser("check"); c.add_argument("plano")
    r = sub.add_parser("run"); r.add_argument("plano"); r.add_argument("steps", nargs="*")
    o = sub.add_parser("op"); o.add_argument("op"); o.add_argument("params", nargs="?", default="{}"); o.add_argument("--doc")
    i = sub.add_parser("ilhas"); i.add_argument("tag"); i.add_argument("--handle", required=True)
    i.add_argument("--topo", type=float, required=True); i.add_argument("--piso", type=float, default=0)
    i.add_argument("--passo", type=float, default=3000); i.add_argument("--giro", type=float, default=40); i.add_argument("--doc")
    k = sub.add_parser("cores"); k.add_argument("--servicos", default=",".join(normas.SERVICO)); k.add_argument("--doc")
    a = ap.parse_args(argv)

    if a.cmd == "start":
        ipc.start()
    elif a.cmd == "check":
        erros = _check(plano.carrega(a.plano))
        print("\n".join(erros) or "ok")
        return 1 if erros else 0
    elif a.cmd == "run":
        p = plano.carrega(a.plano)
        erros = _check(p)
        if erros:
            print("\n".join(erros)); return 1
        plano.Plano(p, log=lambda *x: print(*x, flush=True)).run(a.steps or plano.STEPS)
    elif a.cmd == "op":
        print(json.dumps(ipc.call(a.op, json.loads(a.params), doc=a.doc), ensure_ascii=False, indent=1))
    elif a.cmd == "ilhas":
        p = {"documento": a.doc, "ilhas": [{"tag": a.tag, "handle": a.handle, "topo": a.topo, "piso_base": a.piso,
                                            "passo": a.passo, "giro": a.giro}]}
        plano.Plano(p).ilhas()
    elif a.cmd == "cores":
        p = {"documento": a.doc, "cores": {"servicos": a.servicos.split(",")}}
        plano.Plano(p).cores()
    return 0


if __name__ == "__main__":
    sys.exit(main())
