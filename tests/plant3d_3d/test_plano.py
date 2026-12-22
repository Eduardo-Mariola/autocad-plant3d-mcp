"""Plan logic without AutoCAD."""
import json
from pathlib import Path

from autocad_mcp.plant3d_3d import cli, normas, plano

EX = Path(__file__).resolve().parents[2] / "examples" / "plano_coluna_ilhas.json"


def test_exemplo_valido():
    assert cli._check(plano.carrega(EX)) == []


def test_cotas_ilhas_a_cada_3m():
    z = plano.cotas_ilhas(3000, 20000, 3000)
    assert z[-1] == 20000 and len(z) == 6
    assert all(b - a <= 3000 for a, b in zip([3000] + z, z))


def test_trim_360_zigzag_e_gaiola():
    cats = [{"Name": "EQCYLINDER", "i": 1, "parameters": [{"Name": "D", "Value": "39.37"}]},
            {"Name": "EQ_ACC_SKIRT", "i": 3, "parameters": [{"Name": "H", "Value": str(2000 / 25.4)}]}]
    add = plano.ilhas_trim(cats, {"tag": "T", "piso_base": 3000, "topo": 12000})
    a3 = [t["params"]["A3"] for t in add]
    assert a3 == [0, 40, -40]   # 3000->12000: 3 flights of 3 m
    assert all(t["params"]["A2"] == 0 and t["key"] == "EQ_ACC_PLATFORM" for t in add)
    assert "3'-0\"" in add[0]["params"]["CageSetting"]
    assert abs(add[0]["params"]["H"] - round(4000 / 25.4, 3)) < 1e-6   # 6000 - skirt 2000


def test_retangulos_com_abertura():
    r = plano.retangulos(0, 0, 10, 10, [(4, 4, 6, 6, "x")])
    assert len(r) == 8 and sum((c - a) * (d - b) for a, b, c, d in r) == 96


def test_tubo_vertical_vira_elevacao():
    args = plano.comando_tubo({"pontos": [[0, 0, 600], [1000, 0, 600], [1000, 0, 3000]]}, lambda v: v)
    assert args[-3:] == ["_E", "3000.0000", ""]


def test_tubo_nao_ortogonal_reprovado():
    p = {"documento": "x", "tubos": [{"tag": "t", "pontos": [[0, 0, 0], [10, 10, 0]]}]}
    assert cli._check(p)


def test_cor_por_servico():
    assert normas.cor_servico("AC") == normas.NBR6493["alaranjado"]
    assert normas.cor_servico("LS") == normas.NBR6493["branco"]
