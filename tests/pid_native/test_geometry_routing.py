from autocad_mcp.pid_native import geometry, routing

INV = {
    "drawing": "test.dwg",
    "assets": [
        {"rowid": 1, "class_name": "HorizontalCentrifugalPump", "tag": "P-1", "handle": "A1",
         "min": [0, 0], "max": [1, 1]},
        {"rowid": 2, "class_name": "GateValve", "tag": "HA-1", "handle": "A2",
         "min": [0.5, 0.5], "max": [1.5, 1.5]},
        {"rowid": None, "class_name": "(BlockReference)", "handle": "T1", "min": [0.8, 0.8], "max": [1.2, 1.0]},
        {"rowid": None, "class_name": "(BlockReference)", "handle": "T2", "min": [1.25, 0.8], "max": [1.6, 1.0]},
        {"rowid": None, "class_name": "(Line)", "handle": "R1", "layer": "0", "min": [5, 5], "max": [6, 5]},
        {"rowid": None, "class_name": "(BlockReference)", "handle": "FRAME", "min": [-1, -1], "max": [30, 20]},
    ],
    "lines": [
        {"rowid": 10, "class_name": "Primary", "handle": "L1", "vertices": [[1, 0.5], [4, 0.5], [4, 3]]},
        {"rowid": 11, "class_name": "Primary", "handle": "L2", "vertices": [[2, 2], [3, 3]]},
        {"rowid": 12, "class_name": "Electrical", "handle": "S1", "vertices": [[0, 5], [3, 5]]},
    ],
}


def test_split_drops_frame_and_finds_raw_entities():
    s = geometry.split(INV)
    assert {y["handle"] for y in s["labels"]} == {"T1", "T2"}
    assert [r["handle"] for r in s["raw"]] == ["R1"]
    assert len(s["segments"]) == 4


def test_audit_counts():
    a = geometry.audit(INV)
    assert a["diagonal_segments"] == 1
    assert a["overlapping_symbols"] == 1
    assert a["labels_over_symbols"] == 2
    assert a["counts"]["raw_autocad_entities"] == 1


def test_label_collisions():
    r = geometry.label_collisions(INV)
    assert r["glued_label_pairs"] == 1
    # T1 holds the valve's centre: inserted on it, so covering the valve is by construction
    assert r["labels_covering_symbols"] == 2


def test_audit_excuses_parts_drawn_on_their_parent():
    inv = {"drawing": "t.dwg", "assets": [
        {"rowid": 1, "class_name": "Vessel", "tag": "V-1", "min": [0, 0], "max": [2, 4]},
        {"rowid": 2, "class_name": "FlangedNozzle", "tag": "N-1", "min": [1.9, 1], "max": [2.2, 1.2]},
        {"rowid": 3, "class_name": "ControlValve", "tag": "FCV-1", "min": [5, 0], "max": [5.4, 0.3]},
        {"rowid": 4, "class_name": "Diaphragm", "min": [5.1, 0.25], "max": [5.3, 0.5]},
        {"rowid": 5, "class_name": "GateValve", "tag": "HA-1", "min": [1.5, 3.5], "max": [2.5, 4.5]},
        # valve label: tag above the actuator, size below the valve; together they
        # straddle the valve and its line, neither text touches them
        {"rowid": None, "class_name": "(BlockReference)", "handle": "L1", "min": [5.0, -0.35],
         "max": [5.6, 0.75], "texts": [[5.0, 0.6, 5.6, 0.75], [5.0, -0.35, 5.4, -0.2]]},
    ], "lines": [{"rowid": 10, "class_name": "Primary", "handle": "P1",
                  "vertices": [[4, 0.15], [7, 0.15]]}]}
    a = geometry.audit(inv, {"owner": {2: 1, 4: 3}})
    assert a["overlapping_symbols"] == 1  # only the gate valve sitting on the vessel
    assert a["labels_over_symbols"] == 0 and a["labels_over_lines"] == 0
    assert a["counts"]["labels_measured_by_text"] == 1
    # a nozzle over equipment that does not own it is a real overlap
    assert geometry.audit(inv, {"owner": {2: 99, 4: 3}})["overlapping_symbols"] == 2
    # without the database the class names decide
    assert geometry.audit(inv)["overlapping_symbols"] == 1


def test_relations_name_the_parent(dcf_path):
    from autocad_mcp.pid_native import dcf

    con = dcf.connect(dcf_path)
    try:
        rel = geometry.relations_from_dcf(con)
    finally:
        con.close()
    assert rel["owner"] == {160: 100, 161: 110}


def test_open_ends():
    r = geometry.open_ends(INV)
    ends = {(e["rowid"], e["end"]) for e in r["ends"]}
    assert ends == {(10, "end"), (11, "start"), (11, "end")}  # L1 starts on the pump outline


def _orthogonal(vs):
    return all(abs(vs[i][0] - vs[i + 1][0]) < 1e-9 or abs(vs[i][1] - vs[i + 1][1]) < 1e-9
               for i in range(len(vs) - 1))


def test_route_straight():
    r = routing.route((0, 0), (5, 0), [], (-1, -1, 10, 10))
    assert r["ok"] and r["vertices"] == [[0, 0], [5, 0]]


def test_route_goes_around_a_symbol():
    box = (2, -1, 3, 1)
    r = routing.route((0, 0), (5, 0), [box], (-1, -3, 10, 10))
    assert r["ok"]
    vs = [tuple(v) for v in r["vertices"]]
    assert _orthogonal(vs)
    assert routing.route_ok(vs, [box])


def test_route_grid_fallback_in_a_corridor():
    # walls force the simple router out; the grid search must thread the gap
    walls = [(2, -5, 2.2, 3), (4, -3, 4.2, 5)]
    r = routing.route((0, 0), (6, 0), walls, (-1, -5, 8, 5))
    assert r["ok"] and _orthogonal([tuple(v) for v in r["vertices"]])
    assert routing.route_ok([tuple(v) for v in r["vertices"]], walls)
