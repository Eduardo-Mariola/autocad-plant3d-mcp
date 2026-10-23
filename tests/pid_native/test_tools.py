import asyncio
import json

from autocad_mcp.pid_native import tools


def test_server_registers_pid_tools():
    from autocad_mcp.server import mcp

    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"pid_native", "pid_qa"} <= names


def test_trim_keeps_counts():
    out = tools._trim({"a": list(range(10)), "b": {"c": list(range(3))}}, 4)
    assert out["a"] == [0, 1, 2, 3] and out["a_omitted"] == 6
    assert out["b"]["c"] == [0, 1, 2]


def test_pid_qa_database_operation(dcf_path):
    from autocad_mcp.server import mcp

    res = asyncio.run(mcp.call_tool("pid_qa", {"operation": "connectivity",
                                               "data": {"project": dcf_path}}))
    blocks = res[0] if isinstance(res, tuple) else res
    text = blocks[0].text
    payload = json.loads(text)
    assert payload["ok"] and payload["result"]["by_sheet"]["P&ID - VC1.dwg"]["free_end"] == [121]


def test_pid_qa_route_with_inventory():
    from autocad_mcp.server import mcp

    inv = {"assets": [{"class_name": "Vessel", "min": [2, -1], "max": [3, 1]}], "lines": []}
    res = asyncio.run(mcp.call_tool("pid_qa", {"operation": "route", "data": {
        "inventory": inv, "from": [0, 0], "to": [5, 0], "limits": [-1, -3, 10, 10]}}))
    blocks = res[0] if isinstance(res, tuple) else res
    payload = json.loads(blocks[0].text)
    assert payload["ok"] and payload["result"]["ok"]
