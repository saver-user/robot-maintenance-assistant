"""Tests for the standard stdio MCP server (JSON-RPC 2.0 + 7 tools + resources + prompts)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

from src.mcp.server import SERVER_NAME, SERVER_VERSION, MCPServer, serve_stdio
from src.rag.retriever import _tokenize_zh


def _call_tool(server: MCPServer, name: str, arguments: dict | None = None, req_id: int = 1):
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
    )
    assert resp is not None and "result" in resp
    return resp["result"]


def test_mcp_handshake_and_discovery():
    server = MCPServer()
    init = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "pytest"}},
        }
    )
    assert init["result"]["protocolVersion"] == "2025-03-26"
    assert init["result"]["serverInfo"] == {"name": SERVER_NAME, "version": SERVER_VERSION}
    assert "tools" in init["result"]["capabilities"]
    assert "resources" in init["result"]["capabilities"]
    assert "prompts" in init["result"]["capabilities"]

    # Notification must NOT produce a response
    assert (
        server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
        is None
    )
    assert server.initialized is True
    assert server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}

    tools = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})[
        "result"
    ]["tools"]
    names = {t["name"] for t in tools}
    assert {
        "lookup_fault_code",
        "search_maintenance_manual",
        "query_work_orders",
        "diagnose_robot_fault",
        "inspect_plc_scenario",
        "list_workbench_records",
        "check_system_health",
    }.issubset(names)
    for t in tools:
        assert t["annotations"]["readOnlyHint"] is True
        assert t["annotations"]["destructiveHint"] is False


def test_mcp_tools_offline_end_to_end(tmp_path, monkeypatch):
    from src import config
    from src.workbench import app as wb_app

    monkeypatch.setattr(wb_app, "RUNTIME", tmp_path)
    monkeypatch.setattr(config.settings, "llm_api_key", "")

    server = MCPServer()

    # 1. Exact fault code & wildcard list
    res_code = _call_tool(server, "lookup_fault_code", {"code": "e1001"})
    assert res_code["isError"] is False
    data_code = json.loads(res_code["content"][0]["text"])
    assert data_code["found"] is True
    assert data_code["record"]["code"] == "E1001"

    res_all = _call_tool(server, "lookup_fault_code", {"code": "*"})
    assert json.loads(res_all["content"][0]["text"])["count"] >= 5

    # 2. Manual search ranks authoritative fault_code E1001 first
    res_search = _call_tool(
        server,
        "search_maintenance_manual",
        {"query": "机器人报 E1001 关节过温，夏季下午频繁出现", "top_k": 3},
    )
    assert res_search["isError"] is False
    hits = json.loads(res_search["content"][0]["text"])["results"]
    assert len(hits) == 3
    assert hits[0]["doc_type"] == "fault_code"
    assert "E1001" in hits[0]["content"]

    # 3. Historical work orders + spare parts
    res_wo = _call_tool(
        server,
        "query_work_orders",
        {"fault_description": "编码器通讯丢失 E2001", "fault_type": "电气"},
    )
    wo_data = json.loads(res_wo["content"][0]["text"])
    assert len(wo_data["matched_orders"]) >= 1
    assert len(wo_data["recommended_spare_parts"]) >= 1

    # 4. Offline evidence-gated diagnosis (even if use_llm=True without key -> safe fallback)
    res_diag = _call_tool(
        server,
        "diagnose_robot_fault",
        {"fault_description": "上电就报 E2002 驱动器过流，无法使能", "use_llm": True},
    )
    diag_data = json.loads(res_diag["content"][0]["text"])
    assert diag_data["mode"] == "offline_evidence_triage"
    assert diag_data["evidence_gate"]["sufficient"] is True
    assert diag_data["diagnosis"]["fault_type"] == "电气"
    assert len(diag_data["diagnosis"]["possible_causes"]) >= 1
    assert len(diag_data["diagnosis"]["evidence"]) >= 1

    # 5. Deterministic PLC simulation inspection
    res_plc = _call_tool(server, "inspect_plc_scenario", {"scenario": "mapping"})
    plc_data = json.loads(res_plc["content"][0]["text"])
    assert plc_data["synthetic"] is True
    assert plc_data["read_only"] is True
    assert any(f["code"] == "READY_MAPPING" for f in plc_data["findings"])

    bad_plc = _call_tool(server, "inspect_plc_scenario", {"scenario": "nonexistent"})
    assert bad_plc["isError"] is True

    # 6. Workbench records read-only snapshot
    res_wb = _call_tool(server, "list_workbench_records", {"limit": 5})
    wb_data = json.loads(res_wb["content"][0]["text"])
    assert wb_data["devices_count"] >= 1
    assert wb_data["orders_count"] >= 1
    assert "dashboard" in wb_data

    # 7. System health
    res_health = _call_tool(server, "check_system_health")
    health = json.loads(res_health["content"][0]["text"])
    assert health["status"] == "ok"
    assert health["version"] == SERVER_VERSION
    assert health["vision_anomaly_engine"]["patchcore_ready"] is True


def test_mcp_resources_prompts_and_errors():
    server = MCPServer()

    resources = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "resources/list"})[
        "result"
    ]["resources"]
    assert len(resources) == 3

    for res in resources:
        read = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "resources/read",
                "params": {"uri": res["uri"]},
            }
        )
        assert read["result"]["contents"][0]["mimeType"] == "application/json"
        json.loads(read["result"]["contents"][0]["text"])

    missing_res = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "resources/read",
            "params": {"uri": "maintenance://unknown"},
        }
    )
    assert missing_res["error"]["code"] == -32002

    prompts = server.handle_message({"jsonrpc": "2.0", "id": 4, "method": "prompts/list"})[
        "result"
    ]["prompts"]
    assert {p["name"] for p in prompts} == {"robot_fault_triage", "shift_handover_brief"}

    prompt = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "prompts/get",
            "params": {
                "name": "robot_fault_triage",
                "arguments": {"fault_description": "E1001 关节过温"},
            },
        }
    )
    assert "E1001" in prompt["result"]["messages"][0]["content"]["text"]

    unknown_method = server.handle_message({"jsonrpc": "2.0", "id": 6, "method": "nope/method"})
    assert unknown_method["error"]["code"] == -32601


def test_mcp_stdio_framing_and_cli_subprocess():
    stdin = io.StringIO(
        "\n".join(
            [
                "{broken json",
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            ]
        )
        + "\n"
    )
    stdout = io.StringIO()
    serve_stdio(stdin=stdin, stdout=stdout)
    lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
    assert len(lines) == 3
    assert lines[0]["error"]["code"] == -32700
    assert lines[1]["id"] == 1 and lines[1]["result"] == {}
    assert lines[2]["id"] == 2 and len(lines[2]["result"]["tools"]) == 7

    # Real subprocess check via `python main.py mcp`
    root = Path(__file__).resolve().parent.parent
    req = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05"},
            }
        )
        + "\n"
    )
    proc = subprocess.run(
        [sys.executable, str(root / "main.py"), "mcp"],
        input=req,
        text=True,
        capture_output=True,
        cwd=str(root),
        timeout=30,
        check=True,
    )
    reply = json.loads(proc.stdout.strip().splitlines()[0])
    assert reply["id"] == 99
    assert reply["result"]["serverInfo"]["name"] == SERVER_NAME


def test_industrial_tokenizer_normalizes_and_weights_codes():
    tokens = _tokenize_zh("机器人报 e1001，3号关节过温！")
    assert tokens.count("E1001") == 3
    assert tokens.count("3号关节") == 3
    assert "，" not in tokens
    assert "的" not in _tokenize_zh("机器人的关节")
