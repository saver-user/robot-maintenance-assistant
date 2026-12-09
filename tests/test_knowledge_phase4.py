"""Phase 4 regressions: knowledge lifecycle, non-destructive ingest, PDF/sections & model filter."""

import importlib

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from src.rag import ingestion
from src.rag.retriever import HybridRetriever
from src.workbench.security import provision

wb = importlib.import_module("src.workbench.app")
workflow = importlib.import_module("src.agent.multimodal.workflow")
PASSWORD = "phase4-knowledge-password"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "0")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    with TestClient(wb.app) as c:
        yield c


def test_non_destructive_ingestion_preserves_index_when_empty(tmp_path, monkeypatch):
    empty_dir = tmp_path / "empty_kb"
    empty_dir.mkdir()
    monkeypatch.setattr(ingestion.settings, "knowledge_dir", str(empty_dir))
    monkeypatch.setattr(
        ingestion,
        "get_vector_store",
        lambda: pytest.fail("empty corpus must abort BEFORE touching vector store"),
    )
    with pytest.raises(RuntimeError, match="知识目录为空"):
        ingestion.run_ingestion()


def test_markdown_section_metadata_chunk_id_and_model_filtering():
    corpus = ingestion.load_knowledge_corpus()
    manual_chunks = [
        d for d in corpus if d.metadata.get("source") == "maintenance_manual_sample.md"
    ]
    assert manual_chunks
    assert all(d.metadata.get("chunk_id") for d in manual_chunks)
    # Real Markdown headings should be captured instead of hardcoded integer 1
    assert any(
        isinstance(d.metadata.get("page"), str) and "安全" in d.metadata["page"]
        for d in manual_chunks
    )

    docs = [
        Document(
            page_content="特有机型焊装臂 A99 专用零点标定步骤",
            metadata={
                "source": "a99.md",
                "doc_type": "manual",
                "robot_model": "weld-a99",
                "chunk_id": "c1",
            },
        ),
        Document(
            page_content="喷涂臂 B77 专用零点标定步骤",
            metadata={
                "source": "b77.md",
                "doc_type": "manual",
                "robot_model": "paint-b77",
                "chunk_id": "c2",
            },
        ),
        Document(
            page_content="通用六轴机器人零点标定安全注意",
            metadata={
                "source": "gen.md",
                "doc_type": "manual",
                "robot_model": "generic-six-axis",
                "chunk_id": "c3",
            },
        ),
    ]
    retriever = HybridRetriever(docs, enable_vectors=False)
    hits = retriever.retrieve("零点标定", k=5, robot_model="weld-a99")
    models = {d.metadata["robot_model"] for d in hits}
    assert "weld-a99" in models
    assert "generic-six-axis" in models
    assert "paint-b77" not in models


def test_knowledge_lists_all_files_including_plc_reference(client):
    res = client.get("/api/knowledge").json()
    names = {item["name"] for item in res["items"]}
    assert "plc_simulation_reference.md" in names
    assert "maintenance_manual_sample.md" in names
    assert "fault_codes.json" in names
    assert "work_orders.json" in names


def test_case_draft_publish_withdraw_retrieval_lifecycle(client):
    # Open order cannot be converted to a case draft yet
    assert (
        client.post(
            "/api/knowledge/cases", json={"order_id": "WO-DEMO-014", "author": "李工"}
        ).status_code
        == 409
    )

    # Complete LOTO and close WO-DEMO-014
    client.post(
        "/api/orders/WO-DEMO-014/safety-checks",
        json={
            "work_type": "observe_only",
            "operator_name": "李工",
        },
    )
    assert (
        client.post(
            "/api/orders/WO-DEMO-014/close",
            json={
                "actual_cause": "特制紫铜接地母排氧化接触不良",
                "repair_actions": "打磨紫铜接地母排并涂抹导电膏复紧",
                "verification_result": "pass",
                "verification_note": "连续运行 30 节拍无通讯闪断",
                "loto_removed": True,
                "verified_by": "李工",
            },
        ).status_code
        == 200
    )

    draft = client.post(
        "/api/knowledge/cases", json={"order_id": "WO-DEMO-014", "author": "李工"}
    )
    assert draft.status_code == 201, draft.text
    case_id = draft.json()["id"]
    assert draft.json()["status"] == "draft"

    # Draft MUST NOT enter retrieval
    draft_hits = workflow.retrieve("紫铜接地母排氧化", runtime_dir=wb.RUNTIME)
    assert not any(case_id in h["title"] for h in draft_hits)

    # Publish -> immediately retrievable as reviewed non-synthetic knowledge
    pub = client.post(
        f"/api/knowledge/cases/{case_id}/publish",
        json={"reviewer": "王总工", "review_note": "现场验证有效，同意发布"},
    )
    assert pub.status_code == 200
    assert pub.json()["status"] == "published" and pub.json()["version"] == 1

    pub_hits = workflow.retrieve("紫铜接地母排氧化", runtime_dir=wb.RUNTIME)
    matched = next((h for h in pub_hits if case_id in h["title"]), None)
    assert matched is not None
    assert matched["synthetic"] is False

    # Withdraw -> immediately removed from retrieval
    wd = client.post(
        f"/api/knowledge/cases/{case_id}/withdraw",
        json={"reviewer": "王总工", "review_note": "待补充接地电阻基准值"},
    )
    assert wd.status_code == 200 and wd.json()["status"] == "withdrawn"
    wd_hits = workflow.retrieve("紫铜接地母排氧化", runtime_dir=wb.RUNTIME)
    assert not any(case_id in h["title"] for h in wd_hits)

    # Re-publish increments version to 2
    repub = client.post(
        f"/api/knowledge/cases/{case_id}/publish",
        json={"reviewer": "王总工", "review_note": "已补充标准"},
    )
    assert repub.status_code == 200 and repub.json()["version"] == 2


def test_controlled_doc_upload_validation_and_retrieval(client):
    assert (
        client.post(
            "/api/knowledge/upload",
            files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
        ).status_code
        == 415
    )
    assert (
        client.post(
            "/api/knowledge/upload",
            files={"file": ("broken.pdf", b"not a valid pdf", "application/pdf")},
        ).status_code
        == 422
    )

    md_text = "# 专用伺服驱动手册\n\n## 故障 E9888\n出现稀土磁钢退磁报警时须停机更换电机。"
    md_content = md_text.encode()
    uploaded = client.post(
        "/api/knowledge/upload",
        files={"file": ("oem_servo_manual.md", md_content, "text/markdown")},
    )
    assert uploaded.status_code == 201, uploaded.text
    doc_name = uploaded.json()["name"]
    assert uploaded.json()["synthetic"] is False

    hits = workflow.retrieve("E9888 稀土磁钢退磁", runtime_dir=wb.RUNTIME)
    assert any(h["title"] == doc_name and h["synthetic"] is False for h in hits)


def test_phase4_knowledge_rbac_boundaries(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "1")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    for name, role in [("op", "operator"), ("eng", "engineer")]:
        provision(wb.connection, name, PASSWORD, role)

    def sign_in(name):
        c = TestClient(wb.app)
        res = c.post("/api/security/login", json={"username": name, "password": PASSWORD})
        c.headers["X-CSRF-Token"] = res.json()["csrf"]
        return c

    op, eng = sign_in("op"), sign_in("eng")
    draft = op.post(
        "/api/knowledge/cases",
        json={
            "title": "操作员起草案例",
            "symptom": "某轴抖动",
            "actual_cause": "联轴器松动",
            "resolution": "停机按力矩复紧联轴器",
        },
    )
    assert draft.status_code == 201
    cid = draft.json()["id"]

    # Operator cannot publish or upload manuals; engineer can
    assert (
        op.post(f"/api/knowledge/cases/{cid}/publish", json={"reviewer": "op"}).status_code == 403
    )
    assert (
        op.post(
            "/api/knowledge/upload",
            files={"file": ("test.txt", b"hello factory", "text/plain")},
        ).status_code
        == 403
    )
    assert (
        eng.post(f"/api/knowledge/cases/{cid}/publish", json={"reviewer": "eng"}).status_code == 200
    )
    assert (
        eng.post(
            "/api/knowledge/upload",
            files={"file": ("test.txt", b"hello factory", "text/plain")},
        ).status_code
        == 201
    )
