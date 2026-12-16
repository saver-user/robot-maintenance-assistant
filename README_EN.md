# Industrial Robot Maintenance Diagnostic Assistant

[简体中文](README.md) · **English** · [Changelog](CHANGELOG.md)

> **v0.8.0** · Evidence-Gated Industrial RAG + LangGraph Agent + Multimodal Maintenance Workbench + PatchCore/ORB-SSIM Visual Anomaly Inspection + Face-Auth Write Gate + **Standard MCP Server**
>
> License: `AGPL-3.0-only` · Python `3.11+` · Offline-first (zero API keys required for local workbench, PLC twin, BM25 retrieval, visual anomaly inspection & MCP stdio server)

---

## Workbench Showcase

| Unified Multimodal Agent (LangGraph Evidence Fusion) | Visual Evidence (PatchCore / ORB-SSIM / Heatmap) |
| :---: | :---: |
| ![Unified Multimodal Agent](docs/images/multimodal-agent.png) | ![Visual Evidence](docs/images/visual-evidence.png) |

<details open>
<summary><b>Click to expand / collapse: Deterministic PLC Software Twin, Read-back Verification & Rollback</b></summary>

![PLC Software Twin & Rollback](docs/images/plc-twin-repair.png)

</details>

---

## Highlights in v0.8.0

- **Standard MCP Server (`python main.py mcp`)**: JSON-RPC 2.0 stdio server (`2024-11-05` & `2025-03-26`) exposing **7 read-only/simulation tools**, **3 structured resources**, and **2 maintenance prompts** for Claude Desktop, Cursor, Antigravity, and VS Code.
- **Industrial Visual Anomaly Engine**: Baseline comparison via **PatchCore** (ResNet18 when cached / OpenCV multi-scale texture fallback offline) + **ORB/SSIM alignment & anomaly heatmaps** + **Farneback optical flow** + live-frame / video keyframe analysis + optional VLM mechanical fault structuring.
- **Face-Recognition Write Gate**: Optional biometric write-protection middleware (`OpenCV` precheck + VLM/offline match, timed sessions, audit log) alongside 4-role RBAC, dual approval, and hash-chained audit logging.
- **Upgraded Industrial RAG Retrieval**: Domain-aware tokenizer (normalized & 3×-weighted fault codes `E1001`, work orders, axis tags) + exact-code RRF boost raises offline **MRR@5 from `0.7939` → `0.9430` (+18.8%)**, with **`retrievable_recall@5 = 0.9091`** (22/30 retrievable cases) and CI degradation gating.
- **Full Factory Maintenance Workbench (74 API paths / 84 operations)**: Unified multimodal agent, 8-scenario deterministic PLC software twin (read-back, rollback, conflict blocking), equipment ledger & LOTO work-order lifecycle, knowledge review/publish workflow, TPM & spare-parts inventory, and YOLO defect annotation/export.

---

## Quick Start

```bash
# 1. Create virtualenv & install dependencies (Python 3.11+)
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# 2. Offline environment self-check (no API key needed)
python main.py check

# 3. Launch the Unified Multimodal Workbench -> http://127.0.0.1:8765
python main.py workbench
```

### All CLI Modes (`main.py`)

| Command | Description |
|---|---|
| `python main.py workbench` | Unified Multimodal Workbench (`http://127.0.0.1:8765`, default) |
| `python main.py mcp` | Standard MCP stdio server (JSON-RPC 2.0) for external AI clients |
| `python main.py api` | FastAPI text diagnosis service (`http://127.0.0.1:8000/docs`) |
| `python main.py ui` | Streamlit text diagnosis & zero-key demo UI (`http://127.0.0.1:8501`) |
| `python main.py check` | Offline environment, dependency & capability check |
| `python main.py ingest` | Build Chroma vector index (only needed when Embedding API is configured) |
| `python main.py eval` | Run the 30-case LLM-as-Judge evaluation suite |

### Docker Compose

```bash
docker compose up --build -d
# Open http://127.0.0.1:8765
```

---

## Using as an MCP Server

Add this snippet to Claude Desktop, Cursor, or any MCP-compatible client:

```json
{
  "mcpServers": {
    "robot-maintenance-assistant": {
      "command": "/path/to/.venv/bin/python",
      "args": ["/path/to/robot-maintenance-assistant/main.py", "mcp"]
    }
  }
}
```

### Exposed MCP Capabilities

- **Tools (all read-only / simulation-safe)**:
  - `lookup_fault_code` — Exact/fuzzy lookup or full catalog listing of robot fault codes
  - `search_maintenance_manual` — Hybrid BM25/vector RRF search with `robot_model` & `doc_type` filters
  - `query_work_orders` — Similar historical work-order search & spare-parts recommendations
  - `diagnose_robot_fault` — Evidence-gated diagnosis (offline deterministic triage by default; upgrades to LangGraph LLM when `use_llm=true` and configured)
  - `inspect_plc_scenario` — Read-only deterministic inspection across all 8 PLC software-twin fault scenarios
  - `list_workbench_records` — Read-only SQLite snapshot of equipment ledger, active work orders & TPM dashboard
  - `check_system_health` — Knowledge base, model capability & PatchCore/OpenCV vision readiness report
- **Resources**: `maintenance://knowledge/fault-codes`, `maintenance://plc/scenarios`, `maintenance://system/capabilities`
- **Prompts**: `robot_fault_triage`, `shift_handover_brief`

---

## Architecture

```text
Fault Input / Image / PLC Twin / MCP Client
          │
          ├──► Unified Workbench (FastAPI + SQLite + Vanilla JS SPA, 74 paths / 84 ops)
          │      ├─ Multimodal LangGraph Workflow (Vision + PLC + Observation + RAG)
          │      ├─ Industrial Vision (PatchCore + ORB/SSIM Heatmap + Optical Flow + VLM + YOLO Export)
          │      ├─ Deterministic PLC Software Twin (8 scenarios, read-back, rollback, LOTO)
          │      └─ Governance (4-Role RBAC, Dual Approval, Hash-Chained Audit, Face-Auth Write Gate)
          │
          ├──► Text Diagnosis LangGraph (gather_evidence -> diagnose -> Citation Validator + Evidence Gate -> finalize / human_handoff)
          │
          └──► Standard MCP Server (stdio JSON-RPC 2.0 -> 7 Tools, 3 Resources, 2 Prompts)
```

---

## Verified Quality & Benchmarks (v0.8.0)

| Check | Result | Notes |
|---|---|---|
| Python automated tests (`pytest`) | **141 passed** | Offline CI mode (`LLM_API_KEY=''`, `PATCHCORE_OFFLINE=1`) |
| Browser E2E tests (`Playwright`) | **20 passed** | Unified agent, camera capture, PLC twin, RBAC security |
| Static lint (`ruff check`) | **0 issues** | Covers `src/`, `scripts/`, `tests/`, `main.py` |
| Offline retrieval (`scripts/retrieval_metrics.py`) | **MRR@5 = 0.9430**, **retrievable_recall@5 = 0.9091** | Raw `recall@5 = 0.6667` across all 30 cases incl. 8 abstention/refusal cases |
| LLM-as-Judge 30-case benchmark | **0.9650 avg**, **90% pass**, **0 hard failures** | Measured with configured LLM (`eval-20261206-200042.json`) |

---

## Compliance & Boundaries

- All bundled equipment records, manuals, fault codes, and work orders are **synthetic & anonymized**; no proprietary OEM documentation or real factory telemetry is included.
- PLC diagnostics run on an **isolated software twin** — no live industrial bus or physical robot writes are performed.
- Diagnostic outputs are **decision-support recommendations only** and do not replace certified on-site maintenance engineering judgment or LOTO procedures.
- API keys are loaded exclusively via `.env` / environment variables (gitignored). Model weights and field images are not distributed with source code.
