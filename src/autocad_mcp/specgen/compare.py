"""Cross-check an OFFICIAL piping class against a Plant 3D Spec Editor export.

The official side is a list of :class:`~.piping_class.PipingClassEntry` (from
:func:`~.piping_class.parse_workbook`); the export side is a list of
:class:`~.spec_export_reader.SpecExportRow`. Both are keyed by
``(base L-code, round(nominal diameter, 3))`` -- the cross-key validated empirically against the
NXD-2 sample (matched ~229, only-official ~39, only-export ~37).

The report is purely comparative and JSON-serialisable (no bytes/objects):
  * ``only_official`` -- keys in the official class with no export counterpart.
  * ``only_export``   -- keys in the export with no official backing.
  * ``matched``       -- keys in both, plus ``prop_mismatches`` for fields that differ once
                         normalised (schedule, end_type, rating/pressure_class).
  * ``sin_lcode``     -- rows without an L-code, bucketed per side for review (NOT counted as a
                         blind divergence: a missing L-code is a data-quality note, not a mismatch).

Normalisation before comparison avoids false positives from formatting: schedule via
``common.norm_schedule`` (already applied by both readers), end_type upper/trimmed, rating via
``common.norm_rating`` (already applied). Empty values on either side are treated as "not stated"
and never reported as a mismatch.
"""

from __future__ import annotations

from . import common

# The property fields compared on matched keys: (label, official attr, export attr).
_COMPARE_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("schedule", "schedule", "schedule"),
    ("end_type", "end_type", "end_type"),
    ("rating", "rating", "pressure_class"),
)


def _diam_key(diameter: float | None) -> float | None:
    return round(diameter, 3) if diameter is not None else None


def _norm_end(value) -> str | None:
    if value is None:
        return None
    s = str(value).strip().upper()
    return s or None


def _norm_field(field: str, value) -> str | None:
    """Normalise a value for the given compare field so formatting never trips a mismatch."""
    if field == "schedule":
        return common.norm_schedule(value)
    if field == "rating":
        return common.norm_rating(value)
    if field == "end_type":
        return _norm_end(value)
    return None if value in (None, "") else str(value).strip()


def _official_dict(e) -> dict:
    return {
        "lcode": e.lcode,
        "lcode_base": e.lcode_base,
        "diameter": e.main_diameter,
        "schedule": e.schedule,
        "end_type": e.end_type,
        "rating": e.rating,
        "description": (e.description.splitlines()[0] if e.description else "")[:120],
        "sheet": e.sheet,
    }


def _export_dict(row) -> dict:
    return {
        "lcode": row.lcode,
        "lcode_base": row.lcode_base,
        "diameter": row.nominal_diameter,
        "schedule": row.schedule,
        "end_type": row.end_type,
        "pressure_class": row.pressure_class,
        "family": row.family,
        "short_desc": row.short_desc,
    }


def compare(official_entries, export_rows) -> dict:
    """Cross-check official piping-class entries against Spec Editor export rows.

    Returns ``{summary, only_official, only_export, matched, sin_lcode}``:
      * ``only_official`` / ``only_export`` -- lists of side dicts for keys unique to one side.
      * ``matched`` -- ``[{key: {lcode_base, diameter}, official, export}]`` for keys in both.
      * ``prop_mismatches`` -- top-level list of ``{lcode, diameter, campo, valor_oficial,
        valor_export}`` for matched keys whose normalised field values differ.
      * ``sin_lcode`` -- ``{oficial, export}`` buckets of rows lacking an L-code (review only).
      * ``summary`` -- integer counts of every bucket above.
    """
    # --- bucket rows without an L-code separately (review only, not a divergence) ---
    sin_lcode_of = [_official_dict(e) for e in official_entries if not e.lcode_base]
    sin_lcode_ex = [_export_dict(r) for r in export_rows if not r.lcode_base]

    # --- index each side by (base L-code, rounded diameter); keep every row per key ---
    off_by_key: dict[tuple, list] = {}
    for e in official_entries:
        if not e.lcode_base:
            continue
        off_by_key.setdefault((e.lcode_base, _diam_key(e.main_diameter)), []).append(e)

    ex_by_key: dict[tuple, list] = {}
    for r in export_rows:
        if not r.lcode_base:
            continue
        ex_by_key.setdefault((r.lcode_base, _diam_key(r.nominal_diameter)), []).append(r)

    off_keys = set(off_by_key)
    ex_keys = set(ex_by_key)

    # --- visibility: a key holding >1 row collapses to a single representative below, so the
    # extra rows are silently dropped from the comparison. Count them so the report never hides
    # a collision (matching logic itself is unchanged: still 1 representative row per side/key).
    collapsed_keys = sum(1 for v in off_by_key.values() if len(v) > 1)
    collapsed_keys += sum(1 for v in ex_by_key.values() if len(v) > 1)
    dropped_rows = sum(len(v) - 1 for v in off_by_key.values() if len(v) > 1)
    dropped_rows += sum(len(v) - 1 for v in ex_by_key.values() if len(v) > 1)

    only_official = [
        _official_dict(e) for k in sorted(off_keys - ex_keys, key=lambda t: (t[0], t[1] or 0))
        for e in off_by_key[k]
    ]
    only_export = [
        _export_dict(r) for k in sorted(ex_keys - off_keys, key=lambda t: (t[0], t[1] or 0))
        for r in ex_by_key[k]
    ]

    matched: list[dict] = []
    prop_mismatches: list[dict] = []
    for k in sorted(off_keys & ex_keys, key=lambda t: (t[0], t[1] or 0)):
        e = off_by_key[k][0]        # representative row per side (keys are 1:1 in practice)
        r = ex_by_key[k][0]
        matched.append({
            "key": {"lcode_base": k[0], "diameter": k[1]},
            "official": _official_dict(e),
            "export": _export_dict(r),
        })
        for label, off_attr, ex_attr in _COMPARE_FIELDS:
            vo = _norm_field(label, getattr(e, off_attr))
            ve = _norm_field(label, getattr(r, ex_attr))
            # only report when BOTH sides state a value and they differ
            if vo is not None and ve is not None and vo != ve:
                prop_mismatches.append({
                    "lcode": k[0],
                    "diameter": k[1],
                    "campo": label,
                    "valor_oficial": vo,
                    "valor_export": ve,
                })

    summary = {
        "matched": len(matched),
        "only_official": len(only_official),
        "only_export": len(only_export),
        "prop_mismatches": len(prop_mismatches),
        "sin_lcode_oficial": len(sin_lcode_of),
        "sin_lcode_export": len(sin_lcode_ex),
        "claves_colapsadas": collapsed_keys,
        "filas_descartadas_por_colapso": dropped_rows,
    }
    return {
        "summary": summary,
        "only_official": only_official,
        "only_export": only_export,
        "matched": matched,
        "prop_mismatches": prop_mismatches,
        "sin_lcode": {"oficial": sin_lcode_of, "export": sin_lcode_ex},
    }
