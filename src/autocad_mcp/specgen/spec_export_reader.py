"""Read an AutoCAD Plant 3D Spec Editor export (Excel) into normalised rows.

The Spec Editor can export the contents of a spec to an ``.xlsx`` whose ``Spec Data`` sheet
carries one row per sized component. This module parses that sheet into a flat list of
:class:`SpecExportRow`; it is the *export* counterpart of :mod:`piping_class` (the official
side). Only the ``Spec Data`` sheet is read, columns are resolved by HEADER NAME (row 1), never
by fixed index, so a re-ordered export still parses. Fully empty rows are skipped.

Read-only: the workbook is opened ``read_only=True, data_only=True`` and never written back.
"""

from __future__ import annotations

from dataclasses import dataclass

from openpyxl import load_workbook

from . import common
from .common import norm

# The sheet the Spec Editor writes the component rows to.
SPEC_DATA_SHEET = "Spec Data"

# Header label (normalised via ``common.norm``) -> logical field. Several aliases per field so a
# slightly different export header still resolves. First matching alias wins.
_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "material_code": ("material code",),
    "material": ("material",),
    "family": ("long description (family)", "long description family"),
    "short_desc": ("short description",),
    "size_desc": ("long description (size)", "long description size"),
    "size": ("size",),
    "nominal_diameter": ("nominal diameter",),
    "end_type": ("endtype", "end type"),
    "pressure_class": ("pressureclass", "pressure class"),
    "schedule": ("schedule",),
    "size_record_id": ("sizerecordid", "size record id"),
    "pnpid": ("pnpid",),
    "designation": ("component designation",),
}


@dataclass
class SpecExportRow:
    """One row of the Spec Editor export (``Spec Data`` sheet), normalised."""

    lcode: str | None            # Material Code L-code (full, including any -H2 suffix)
    lcode_base: str | None       # L-code with the variant (-H2) suffix stripped
    size: str | None             # Size cell as text, e.g. '3/4"', '1 1/2"'
    nominal_diameter: float | None   # Nominal Diameter (inches)
    end_type: str | None         # EndType (PL / BV / SW ...)
    schedule: str | None         # Schedule (normalised to catalog vocab)
    pressure_class: str | None   # PressureClass (normalised, digits only)
    material: str | None         # Material
    family: str | None           # Long Description (Family)
    short_desc: str | None       # Short Description
    size_record_id: str | None   # SizeRecordId (opaque text)
    pnpid: str | None            # PnPID (opaque text)


def _header_index(header_row: tuple) -> dict[str, int]:
    """Map a normalised header label to its 0-based column index (first occurrence wins)."""
    idx: dict[str, int] = {}
    for i, cell in enumerate(header_row):
        key = norm(cell)
        if key and key not in idx:
            idx[key] = i
    return idx


def _resolve(idx: dict[str, int], field: str) -> int | None:
    """Resolve a logical field to a column index by its aliases (exact normalised match)."""
    for alias in _COLUMN_ALIASES[field]:
        if alias in idx:
            return idx[alias]
    return None


def _cell(row: tuple, col: int | None) -> object | None:
    if col is None or col >= len(row):
        return None
    return row[col]


def _cell_str(row: tuple, col: int | None) -> str | None:
    v = _cell(row, col)
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def parse_spec_export(path: str) -> list[SpecExportRow]:
    """Parse the ``Spec Data`` sheet of a Plant 3D Spec Editor export into normalised rows.

    Raises :class:`ValueError` (message in Spanish) when the ``Spec Data`` sheet is absent.
    Fully empty rows are skipped. Columns are resolved by header name (row 1).
    """
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        if SPEC_DATA_SHEET not in wb.sheetnames:
            raise ValueError(
                f"El export no contiene la hoja '{SPEC_DATA_SHEET}'. "
                f"Hojas encontradas: {', '.join(wb.sheetnames) or 'ninguna'}."
            )
        ws = wb[SPEC_DATA_SHEET]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return []

        idx = _header_index(rows[0])
        c_code = _resolve(idx, "material_code")
        c_material = _resolve(idx, "material")
        c_family = _resolve(idx, "family")
        c_short = _resolve(idx, "short_desc")
        c_size = _resolve(idx, "size")
        c_dnom = _resolve(idx, "nominal_diameter")
        c_end = _resolve(idx, "end_type")
        c_pclass = _resolve(idx, "pressure_class")
        c_sch = _resolve(idx, "schedule")
        c_srid = _resolve(idx, "size_record_id")
        c_pnpid = _resolve(idx, "pnpid")

        result: list[SpecExportRow] = []
        for r in rows[1:]:
            if all(c is None or str(c).strip() == "" for c in r):
                continue   # fully empty row
            lcode = common.extract_lcode(_cell(r, c_code))
            result.append(SpecExportRow(
                lcode=lcode,
                lcode_base=common.base_lcode(lcode),
                size=_cell_str(r, c_size),
                nominal_diameter=common.parse_diameter(_cell(r, c_dnom)),
                end_type=_cell_str(r, c_end),
                schedule=common.norm_schedule(_cell(r, c_sch)),
                pressure_class=common.norm_rating(_cell(r, c_pclass)),
                material=_cell_str(r, c_material),
                family=_cell_str(r, c_family),
                short_desc=_cell_str(r, c_short),
                size_record_id=_cell_str(r, c_srid),
                pnpid=_cell_str(r, c_pnpid),
            ))
        return result
    finally:
        wb.close()
