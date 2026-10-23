"""Unit tests for the compare_export feature: spec_export_reader + compare + api.

Deterministic and offline: a synthetic Spec Editor export (.xlsx with a 'Spec Data' sheet) is
built with openpyxl, and the official side is a handful of hand-built PipingClassEntry objects.
No real sample files are touched here (see test_smoke_compare_export for that).
"""

from __future__ import annotations

import pytest
from openpyxl import Workbook

from autocad_mcp.specgen import api as specgen_api
from autocad_mcp.specgen.compare import compare
from autocad_mcp.specgen.piping_class import PipingClassEntry
from autocad_mcp.specgen.spec_export_reader import parse_spec_export

SPEC_DATA_HEADER = [
    "Long Description (Family)", "Material", "Material Code", "Long Description (Size)",
    "Short Description", "Size", "Nominal Diameter", "EndType", "PressureClass",
    "Schedule", "WallThickness", "SizeRecordId", "PnPID", "Component Designation",
]


def _write_export(path, rows):
    """rows: list of dicts keyed by header label; missing keys -> blank cell."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Spec Data"
    ws.append(SPEC_DATA_HEADER)
    for r in rows:
        ws.append([r.get(h) for h in SPEC_DATA_HEADER])
    wb.save(path)


def _official(lcode, diam, sch=None, end=None, rating=None, desc="pieza"):
    from autocad_mcp.specgen import common
    return PipingClassEntry(
        sheet="TUBERIA", family="", type_="", unicode_code="", description=desc,
        lcode=lcode, lcode_base=common.base_lcode(lcode), is_hydrogen=False,
        main_diameter=diam, branch_diameter=None, schedule=sch, rating=rating, end_type=end,
    )


# ------------------------------------------------------------------ spec_export_reader
def test_reader_parses_known_rows(tmp_path):
    p = tmp_path / "export.xlsx"
    _write_export(p, [
        {"Material Code": "L-1276", "Size": '3/4"', "Nominal Diameter": 0.75,
         "EndType": "BV", "Schedule": "80", "PressureClass": "150",
         "SizeRecordId": "abc", "PnPID": "42", "Long Description (Family)": "Pipe",
         "Short Description": "PIPE 3/4"},
        {"Material Code": "L-1276", "Size": "1 1/2\"", "Nominal Diameter": 1.5,
         "EndType": "BV", "Schedule": "160"},
    ])
    rows = parse_spec_export(str(p))
    assert len(rows) == 2
    assert rows[0].lcode == "L-1276"
    assert rows[0].lcode_base == "L-1276"
    assert rows[0].nominal_diameter == 0.75
    assert rows[0].schedule == "80"
    assert rows[0].pressure_class == "150"
    assert rows[0].size_record_id == "abc"
    assert rows[1].nominal_diameter == 1.5


def test_reader_skips_empty_rows(tmp_path):
    p = tmp_path / "export.xlsx"
    _write_export(p, [
        {"Material Code": "L-100", "Nominal Diameter": 1},
        {},  # fully empty -> skipped
        {"Material Code": "L-200", "Nominal Diameter": 2},
    ])
    rows = parse_spec_export(str(p))
    assert len(rows) == 2


def test_reader_strips_h2_suffix(tmp_path):
    p = tmp_path / "export.xlsx"
    _write_export(p, [{"Material Code": "L-1276-H2", "Nominal Diameter": 1}])
    rows = parse_spec_export(str(p))
    assert rows[0].lcode == "L-1276-H2"
    assert rows[0].lcode_base == "L-1276"


def test_reader_missing_sheet_raises_spanish(tmp_path):
    p = tmp_path / "nosheet.xlsx"
    wb = Workbook()
    wb.active.title = "Otra"
    wb.save(p)
    with pytest.raises(ValueError) as exc:
        parse_spec_export(str(p))
    assert "Spec Data" in str(exc.value)


def test_reader_columns_by_name_not_index(tmp_path):
    """Re-ordered headers still resolve because we map by name."""
    p = tmp_path / "export.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Spec Data"
    ws.append(["Nominal Diameter", "Material Code", "Schedule"])
    ws.append([2.0, "L-500", "40"])
    wb.save(p)
    rows = parse_spec_export(str(p))
    assert rows[0].lcode == "L-500"
    assert rows[0].nominal_diameter == 2.0
    assert rows[0].schedule == "40"


def test_reader_row_without_lcode(tmp_path):
    p = tmp_path / "export.xlsx"
    _write_export(p, [{"Nominal Diameter": 3, "Schedule": "STD"}])
    rows = parse_spec_export(str(p))
    assert rows[0].lcode is None
    assert rows[0].lcode_base is None
    assert rows[0].nominal_diameter == 3


# ------------------------------------------------------------------ compare
def test_compare_buckets():
    official = [
        _official("L-100", 1.0, sch="80", end="BV"),      # matched
        _official("L-200", 2.0, sch="40"),                # only official
        _official("L-478", 3.0),                          # only official (blocked class)
        _official(None, 0.5),                             # sin_lcode oficial
    ]
    from autocad_mcp.specgen.spec_export_reader import SpecExportRow
    export = [
        SpecExportRow(lcode="L-100", lcode_base="L-100", size='1"', nominal_diameter=1.0,
                      end_type="BV", schedule="80", pressure_class=None, material=None,
                      family="Pipe", short_desc="P", size_record_id="x", pnpid="1"),
        SpecExportRow(lcode="L-999", lcode_base="L-999", size='4"', nominal_diameter=4.0,
                      end_type=None, schedule=None, pressure_class=None, material=None,
                      family="Pipe", short_desc="P", size_record_id="y", pnpid="2"),
        SpecExportRow(lcode=None, lcode_base=None, size=None, nominal_diameter=None,
                      end_type=None, schedule=None, pressure_class=None, material=None,
                      family=None, short_desc=None, size_record_id=None, pnpid=None),
    ]
    cmp = compare(official, export)
    s = cmp["summary"]
    assert s["matched"] == 1
    assert s["only_official"] == 2   # L-200, L-478
    assert s["only_export"] == 1     # L-999
    assert s["sin_lcode_oficial"] == 1
    assert s["sin_lcode_export"] == 1
    assert s["prop_mismatches"] == 0
    only_off_codes = {d["lcode_base"] for d in cmp["only_official"]}
    assert only_off_codes == {"L-200", "L-478"}


def test_compare_reports_collapsed_keys():
    """Two official rows sharing (lcode_base, rounded diameter) collapse to one representative;
    the summary must surface that a collision happened instead of hiding it."""
    official = [
        _official("L-100", 1.0, sch="80"),   # same key as the next row
        _official("L-100", 1.0, sch="160"),  # collides -> collapsed
    ]
    cmp = compare(official, [])
    s = cmp["summary"]
    assert s["claves_colapsadas"] >= 1
    assert s["filas_descartadas_por_colapso"] >= 1


def test_compare_prop_mismatch_normalised():
    official = [_official("L-100", 1.0, sch="SCH 80", end="bv", rating="150 #")]
    from autocad_mcp.specgen.spec_export_reader import SpecExportRow
    export = [SpecExportRow(
        lcode="L-100", lcode_base="L-100", size='1"', nominal_diameter=1.0,
        # schedule differs (160 vs 80); end_type same after normalisation; rating same
        end_type="BV", schedule="160", pressure_class="150", material=None,
        family="Pipe", short_desc="P", size_record_id="x", pnpid="1")]
    cmp = compare(official, export)
    assert cmp["summary"]["matched"] == 1
    mm = cmp["prop_mismatches"]
    assert len(mm) == 1
    assert mm[0]["campo"] == "schedule"
    assert mm[0]["valor_oficial"] == "80"
    assert mm[0]["valor_export"] == "160"


def test_compare_no_false_positive_on_empty_field():
    """A field stated on one side but blank on the other is NOT a mismatch."""
    official = [_official("L-100", 1.0, sch="80", end=None)]
    from autocad_mcp.specgen.spec_export_reader import SpecExportRow
    export = [SpecExportRow(
        lcode="L-100", lcode_base="L-100", size='1"', nominal_diameter=1.0,
        end_type="BV", schedule=None, pressure_class=None, material=None,
        family="Pipe", short_desc="P", size_record_id="x", pnpid="1")]
    cmp = compare(official, export)
    assert cmp["summary"]["prop_mismatches"] == 0


# ------------------------------------------------------------------ api.compare_export
def test_api_compare_export_writes_xlsx(tmp_path):
    p = tmp_path / "export.xlsx"
    _write_export(p, [
        {"Material Code": "L-100", "Nominal Diameter": 1.0, "Schedule": "80", "EndType": "BV"},
        {"Material Code": "L-999", "Nominal Diameter": 4.0},
    ])

    # a minimal official workbook the parser accepts (family sheet with DESCRIPCION + L CODE)
    off = tmp_path / "official.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "TUBERIA"
    ws.append(["FAMILIA", "TIPO", "UNICODE", "DESCRIPCION", "Ø MA.", "SCH MA.", "RATING", "L CODE"])
    ws.append(["Tuberia", "PIPE", "U1", "Tubo biselado 1in", 1.0, "80", "", "L-100"])
    ws.append(["Tuberia", "PIPE", "U2", "Tubo biselado 2in", 2.0, "40", "", "L-200"])
    wb.save(off)

    out = tmp_path / "out"
    res = specgen_api.compare_export(str(off), str(p), out_dir=str(out))
    assert res["ok"] is True
    assert res["review_xlsx"].endswith("DIVERGENCIAS_SPEC.xlsx")
    assert (out / "DIVERGENCIAS_SPEC.xlsx").exists()
    s = res["summary"]
    assert s["matched"] == 1
    assert s["only_official"] == 1   # L-200
    assert s["only_export"] == 1     # L-999
    # dict must be JSON-serialisable
    import json
    json.dumps(res)


def test_api_compare_export_missing_sheet(tmp_path):
    off = tmp_path / "official.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "TUBERIA"
    ws.append(["DESCRIPCION", "Ø MA.", "L CODE"])
    ws.append(["Tubo 1in", 1.0, "L-100"])
    wb.save(off)

    bad = tmp_path / "bad.xlsx"
    wb2 = Workbook()
    wb2.active.title = "Otra"
    wb2.save(bad)

    res = specgen_api.compare_export(str(off), str(bad))
    assert res["ok"] is False
    assert "Spec Data" in res["error"]
