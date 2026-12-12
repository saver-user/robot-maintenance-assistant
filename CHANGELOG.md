# Changelog

All notable changes to **robot-maintenance-assistant** are documented in this file.

## [0.8.0] - 2026-12-12

### Added
- **Standard MCP Server (`src/mcp/server.py`, `python main.py mcp`)**:
  - JSON-RPC 2.0 stdio transport supporting MCP protocol `2024-11-05` & `2025-03-26`.
  - 7 read-only / simulation diagnostic tools: `lookup_fault_code`, `search_maintenance_manual`, `query_work_orders`, `diagnose_robot_fault` (offline evidence-gated triage with automatic LangGraph LLM upgrade when configured), `inspect_plc_scenario`, `list_workbench_records`, and `check_system_health`.
  - 3 structured MCP resources (`maintenance://knowledge/fault-codes`, `maintenance://plc/scenarios`, `maintenance://system/capabilities`) and 2 reusable prompts (`robot_fault_triage`, `shift_handover_brief`).
- **Industrial Visual Anomaly Detection (`src/workbench/industrial_anomaly.py`, `src/workbench/vision.py`)**:
  - PatchCore multi-scale anomaly scoring (ResNet18 when cached / OpenCV multi-scale texture fallback in air-gapped environments), ORB/SSIM baseline alignment & heatmap rendering (`/api/evidence/{id}/heatmap`), Farneback optical flow motion analysis, live-frame inspection (`/api/vision/live-frame`), video keyframe analysis (`/api/vision/video/analyze`), VLM structured mechanical fault detection, and device baseline image management (`/api/vision/baselines`).
- **Face-Recognition Write-Permission Gate (`src/workbench/face_auth.py`, `frontend/face-auth.js`)**:
  - OpenCV face presence/sharpness precheck + VLM/offline identity verification, time-limited HTTP-only unlock sessions, bootstrap enrollment, manual lock, configurable TTL, and dedicated face audit trail (`/api/face-auth/*`).
- **Open-Source Documentation & Tooling**:
  - Added bilingual English overview (`README_EN.md`), `CHANGELOG.md`, and MCP protocol test suite (`tests/test_mcp_server.py`).

### Improved
- **RAG Industrial Retrieval (`src/rag/retriever.py`, `scripts/retrieval_metrics.py`)**:
  - Upgraded Chinese/industrial tokenizer: stripped punctuation noise, filtered stop-characters, normalized & 3×-weighted industrial identifiers (`E1001`, `WO-2026-001`, `3号关节`, `J1-J6`), and added exact fault-code boost in RRF fusion.
  - Offline retrieval `MRR@5` improved from **0.7939 → 0.9430** (+18.8%); added `retrievable_recall@5` (**0.9091** on the 22 retrievable samples) and per-category breakdown while preserving the existing CI regression gate.
- **CI & Offline Reliability**:
  - Declared `opencv-python-headless>=4.9` and `numpy>=1.26` in `requirements.txt` and `pyproject.toml`, aligned package & API versions to `0.8.0` (`requires-python >= 3.11`), guarded PatchCore ResNet18 against blocking network downloads in offline/CI runs (`PATCHCORE_OFFLINE=1`), and extended Ruff CI checks to `main.py`.

## [0.7.0] - 2026-12-09

### Added
- Four enterprise pilot domains in the workbench: equipment ledger & work-order lifecycle with LOTO safety gate (`src/workbench/factory.py`), knowledge case review & publishing (`src/workbench/knowledge.py`), TPM preventive maintenance & spare-parts inventory (`src/workbench/operations.py`), and industrial vision defect annotation & YOLO dataset export (`src/workbench/vision.py`).
- P0-1 citation verification & P0-2 evidence gate (`src/rag/evidence_gate.py`) with offline retrieval regression gate in GitHub Actions CI.

## [0.6.0] - 2026-11-28

### Added
- Enterprise security foundation (`src/workbench/security.py`): named user login, 4-role RBAC, two-person approval for sensitive actions, hash-chained audit logs, offline runtime backup/restore (`scripts/runtime_backup.py`), and Docker / Compose deployment acceptance.

## [0.5.0] - 2026-11-24

### Added
- Unified multimodal workbench (`frontend/`, `src/agent/multimodal/workflow.py`) combining camera/image evidence, 8-scenario deterministic PLC software twin (`src/workbench/plc.py`), human observation, and RAG knowledge retrieval with zero-key local fusion.
