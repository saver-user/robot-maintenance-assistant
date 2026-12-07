"""启动能力与监听配置的离线回归，不调用外部模型。"""

from unittest.mock import Mock

import pytest

import main as launcher
from src import config


@pytest.fixture
def no_models(monkeypatch):
    for name in ("llm_api_key", "embedding_api_key", "vision_api_key"):
        monkeypatch.setattr(config.settings, name, "")


def test_text_model_does_not_require_embedding(no_models, monkeypatch):
    monkeypatch.setattr(config.settings, "llm_api_key", "sk-local-test")
    assert config.diagnosis_ready()
    assert not config.embedding_ready()
    assert config.model_capabilities() == {
        "text_model": True, "embedding": False, "vision_model": False, "local": True,
    }


@pytest.mark.parametrize("field", ["llm_api_key", "llm_base_url", "llm_model"])
def test_incomplete_text_configuration_is_not_ready(monkeypatch, field):
    monkeypatch.setattr(config.settings, "llm_api_key", "sk-local-test")
    monkeypatch.setattr(config.settings, field, "   ")
    assert not config.diagnosis_ready()


def test_check_allows_local_demo_without_env_or_keys(no_models, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "ROOT", tmp_path)
    assert launcher.check() == 0
    assert "BM25" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv,expected_host,expected_port",
    [
        (["main.py"], "127.0.0.1", 8765),
        (["main.py", "workbench", "--host", "0.0.0.0", "--port", "18765"], "0.0.0.0", 18765),
    ],
)
def test_workbench_cli_listens_on_requested_address(
    monkeypatch, argv, expected_host, expected_port
):
    import uvicorn

    monkeypatch.delenv("WORKBENCH_HOST", raising=False)
    monkeypatch.delenv("WORKBENCH_PORT", raising=False)
    monkeypatch.setattr("sys.argv", argv)
    run = Mock()
    monkeypatch.setattr(uvicorn, "run", run)
    launcher.main()
    run.assert_called_once_with("src.workbench.app:app", host=expected_host, port=expected_port)


def test_container_host_environment_is_used(monkeypatch):
    import uvicorn

    monkeypatch.setenv("WORKBENCH_HOST", "0.0.0.0")
    monkeypatch.setenv("WORKBENCH_PORT", "18765")
    monkeypatch.setattr("sys.argv", ["main.py", "workbench"])
    run = Mock()
    monkeypatch.setattr(uvicorn, "run", run)
    launcher.main()
    run.assert_called_once_with("src.workbench.app:app", host="0.0.0.0", port=18765)


@pytest.mark.parametrize("port", ["0", "65536", "invalid"])
def test_bad_port_rejected_before_startup(monkeypatch, port):
    monkeypatch.setattr("sys.argv", ["main.py", "workbench", "--port", port])
    with pytest.raises(SystemExit) as exc:
        launcher.main()
    assert exc.value.code == 2


def test_api_missing_text_model_returns_503_without_calling_gateway(monkeypatch):
    from fastapi.testclient import TestClient

    from src.api import main as api

    monkeypatch.setattr(api, "diagnosis_ready", lambda: False)
    monkeypatch.setattr(api, "run_diagnosis", lambda *_: pytest.fail("must not call gateway"))
    response = TestClient(api.app).post("/api/diagnose", json={"fault_description": "关节异响"})
    assert response.status_code == 503


def test_streamlit_enables_text_mode_without_embedding(no_models, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from src.agent import graph

    monkeypatch.setattr(config.settings, "llm_api_key", "sk-local-test")
    monkeypatch.setattr(
        graph, "run_diagnosis", lambda *_: pytest.fail("render must not call model")
    )
    app = AppTest.from_file(str(launcher.ROOT / "ui" / "app.py")).run()
    assert not app.exception
    rendered = "\n".join(str(x.value) for x in app.markdown)
    assert "在线诊断" in rendered
    assert "BM25" in rendered
