from autocad_mcp.pid_native import dcf


def test_sheet_filter_does_not_confuse_vc1_with_vc10():
    assert dcf._match_sheet("P&ID - VC1.dwg", "VC1")
    assert not dcf._match_sheet("P&ID - VC10.dwg", "VC1")
    assert dcf._match_sheet("P&ID - VC10.dwg", "VC10")
    assert dcf._match_sheet("P&ID - VC10.dwg", None)


def test_duplicate_tags_and_question_marks(dcf_path):
    r = dcf.duplicate_tags(dcf_path)
    valves = r["tables"]["HandValves"]
    assert valves["duplicated_tags"] == 1
    assert sorted(x["sheet"] for x in valves["duplicates"]["HA-105"]) == ["P&ID - VC1.dwg", "P&ID - VC10.dwg"]
    flagged = {x["tag"]: x["kind"] for x in r["question_mark_tags"]}
    assert flagged == {"1-PI-3?": "unregistered"}
    # line groups take the sheet of their segments; the orphan group 001 has none
    groups = r["tables"]["PipeLineGroup"]
    assert groups["objects"] == 2


def test_orphans(dcf_path):
    every = dcf.orphans(dcf_path)
    assert every["total"] == 5
    only_vc1 = dcf.orphans(dcf_path, sheet="VC1")
    assert {o["rowid"] for o in only_vc1["by_sheet"]["P&ID - VC1.dwg"]} == {103, 111, 140}
    assert "P&ID - VC10.dwg" not in only_vc1["by_sheet"]


def test_line_groups(dcf_path):
    r = dcf.line_groups(dcf_path)
    assert r["orphan_groups"] == 1
    vc1 = r["per_sheet"]["P&ID - VC1.dwg"]
    assert vc1 == {"groups": 2, "without_service": 1, "without_number": 0, "segments": 2,
                   "segments_without_size_or_spec": 1}


def test_control_loops_from_signal_graph(dcf_path):
    r = dcf.control_loops(dcf_path, sheet="VC1")
    assert len(r["loops"]) == 1
    loop = r["loops"][0]
    assert {m["rowid"] for m in loop["members"]} == {101, 102}
    assert loop["consistent"] is False and r["mixed_numbering"] == 1
    assert [m["rowid"] for m in r["isolated_instruments"]] == [103]


def test_connectivity(dcf_path):
    vc1 = dcf.connectivity(dcf_path)["by_sheet"]["P&ID - VC1.dwg"]
    assert vc1["segments"] == 2 and vc1["both_ends"] == 1
    assert vc1["free_end"] == [121] and vc1["free_start"] == []
    assert vc1["offpage_unpaired"] == [140] and vc1["offpage_without_line"] == [140]


def test_picklists(dcf_path):
    assert dcf.picklists(dcf_path)["picklists"] == ["Equipment_Types"]
    values = dcf.picklists(dcf_path, "Equipment_Types")["values"]
    assert [v["value"] for v in values] == ["P", "T"]
