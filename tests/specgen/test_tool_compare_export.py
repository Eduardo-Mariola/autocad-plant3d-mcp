"""Tests for the compare_export branch of the server.specgen tool (mocked api).

Deterministic: specgen_api.compare_export is monkeypatched to point at a dummy XLSX so no real
files are parsed. Covers attach_files=True -> embedded list, attach_files=False -> JSON string,
and ok=False -> JSON string (no attachment).
"""

from __future__ import annotations

import base64
import json

import pytest
from mcp.types import EmbeddedResource, TextContent

from autocad_mcp import server

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _valid_pc(tmp_path):
    pc = tmp_path / "pc.xlsx"
    pc.write_bytes(b"x")
    exp = tmp_path / "prueba.xlsx"
    exp.write_bytes(b"x")
    return str(pc), str(exp)


@pytest.fixture
def fake_compare(monkeypatch, tmp_path):
    xlsx = tmp_path / "DIVERGENCIAS_SPEC.xlsx"
    xlsx.write_bytes(b"divergences-bytes")
    captured = {}

    def _compare_export(*, piping_class, spec_export, out_dir):
        captured["out_dir"] = out_dir
        return {
            "ok": True,
            "summary": {"matched": 3, "only_official": 1, "only_export": 2,
                        "prop_mismatches": 0, "sin_lcode_oficial": 0, "sin_lcode_export": 0},
            "divergences": {"only_official": [], "only_export": [], "matched": [],
                            "prop_mismatches": [], "sin_lcode": {"oficial": [], "export": []}},
            "review_xlsx": str(xlsx),
        }

    from autocad_mcp.specgen import api as specgen_api
    monkeypatch.setattr(specgen_api, "compare_export", _compare_export)
    return captured


async def _call(data):
    return await server.specgen(operation="compare_export", data=data)


async def test_attach_true_returns_embedded(fake_compare, tmp_path):
    pc, exp = _valid_pc(tmp_path)
    out = await _call({"piping_class": pc, "spec_export": exp, "out": str(tmp_path / "o")})
    assert isinstance(out, list)
    embedded = [c for c in out if isinstance(c, EmbeddedResource)]
    assert len(embedded) == 1
    assert base64.b64decode(embedded[0].resource.blob) == b"divergences-bytes"
    assert any(isinstance(c, TextContent) for c in out)


async def test_attach_false_returns_json(fake_compare, tmp_path):
    pc, exp = _valid_pc(tmp_path)
    out = await _call({"piping_class": pc, "spec_export": exp, "out": str(tmp_path / "o"),
                       "attach_files": False})
    assert isinstance(out, str)
    parsed = json.loads(out)
    assert parsed["ok"] is True
    assert parsed["summary"]["matched"] == 3


async def test_ok_false_returns_json(monkeypatch, tmp_path):
    pc, exp = _valid_pc(tmp_path)

    def _compare_export(*, piping_class, spec_export, out_dir):
        return {"ok": False, "error": "El export no contiene la hoja 'Spec Data'."}

    from autocad_mcp.specgen import api as specgen_api
    monkeypatch.setattr(specgen_api, "compare_export", _compare_export)
    out = await _call({"piping_class": pc, "spec_export": exp})
    assert isinstance(out, str)
    parsed = json.loads(out)
    assert parsed["ok"] is False
    assert "Spec Data" in parsed["error"]


async def test_without_out_uses_temp_dir(fake_compare, tmp_path):
    pc, exp = _valid_pc(tmp_path)
    out = await _call({"piping_class": pc, "spec_export": exp})
    assert isinstance(out, list)
    text = json.loads(out[0].text)
    assert "note" in text
    assert "specgen_" in fake_compare["out_dir"]


async def test_missing_spec_export_errors(tmp_path):
    pc = tmp_path / "pc.xlsx"
    pc.write_bytes(b"x")
    out = await _call({"piping_class": str(pc)})
    assert isinstance(out, str)
    parsed = json.loads(out)
    assert "spec_export" in parsed["error"]


async def test_nonexistent_spec_export_errors(tmp_path):
    pc = tmp_path / "pc.xlsx"
    pc.write_bytes(b"x")
    out = await _call({"piping_class": str(pc), "spec_export": str(tmp_path / "nope.xlsx")})
    assert isinstance(out, str)
    parsed = json.loads(out)
    assert "No existe el export" in parsed["error"]
