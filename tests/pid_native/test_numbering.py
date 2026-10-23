from autocad_mcp.pid_native import numbering

AREAS = {"VC1": 1, "VC10": 10}


def test_valve_numbers_one_hundred_block_per_sheet(dcf_path):
    plan = numbering.plan_valve_numbers(dcf_path, AREAS)
    final = {it["rowid"]: it["props"]["Number"]
             for items in plan["by_sheet"]["pass2"].values() for it in items}
    assert final == {111: "101", 110: "102", 200: "1001"}  # kept their relative order
    assert plan["duplicates_after"] == []
    temp = {it["rowid"]: it["props"]["Number"]
            for items in plan["by_sheet"]["pass1"].values() for it in items}
    assert temp[111] == "101Z"


def test_line_numbers_contiguous_and_ordered(dcf_path):
    plan = numbering.plan_line_numbers(dcf_path, ["VC1"], default_service="P")
    items = {it["rowid"]: it["props"] for it in plan["by_sheet"]["pass2"]["P&ID - VC1.dwg"]}
    assert items[501] == {"LineNumber": "001", "Service": "P"}   # was 003, comes first
    assert items[500] == {"LineNumber": "002"}                   # was 007
    assert plan["ranges"][0] == {"sheet": "P&ID - VC1.dwg", "groups": 2, "from": "001", "to": "002"}


def test_instrument_loops_skip_unchanged(dcf_path):
    plan = numbering.plan_instrument_loops(dcf_path, AREAS)
    changed = {it["rowid"]: it["props"]
               for items in plan["by_sheet"]["pass2"].values() for it in items}
    # loop {101,102} -> 1 (101 already 1), lone 103 -> 2, 201 already area 10 loop 1
    assert changed == {102: {"Area": "1", "LoopNumber": "1"}, 103: {"Area": "1", "LoopNumber": "2"}}
