"""Optional smoke test of compare_export against the real NXD-2 sample files.

Runs only when SPECGEN_NXD2_DIR points at the folder holding the official piping class and the
Spec Editor export (prueba.xlsx); otherwise the whole module is skipped. Checks the orders of
magnitude validated by the probe (matched ~229, only_official ~39, only_export ~37) with slack.
"""

from __future__ import annotations

import glob
import os

import pytest

from autocad_mcp.specgen import api as specgen_api

_DIR = os.environ.get("SPECGEN_NXD2_DIR")
pytestmark = pytest.mark.skipif(not _DIR, reason="SPECGEN_NXD2_DIR no definido")


def _find_official(d):
    hits = glob.glob(os.path.join(d, "*PIPING CLASS*.xlsx"))
    return hits[0] if hits else None


def test_smoke_orders_of_magnitude():
    official = _find_official(_DIR)
    export = os.path.join(_DIR, "prueba.xlsx")
    if not official or not os.path.isfile(export):
        pytest.skip("ficheros de muestra no encontrados en SPECGEN_NXD2_DIR")

    res = specgen_api.compare_export(official, export)
    assert res["ok"] is True
    s = res["summary"]
    # tolerances around the probe's expected figures
    assert 200 <= s["matched"] <= 260, s
    assert 25 <= s["only_official"] <= 55, s
    assert 25 <= s["only_export"] <= 55, s

    # sanity: L-478 (blocked BS 3799) shows up only on the official side
    off_codes = {d["lcode_base"] for d in res["divergences"]["only_official"]}
    assert "L-478" in off_codes
