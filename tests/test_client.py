from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from llmops_studio.app import app

client = TestClient(app)


def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "llmops-studio"}


def test_list_projects_reads_real_project_registry():
    """api.py's project_registry loads the real projects.yaml at import
    time, so this exercises the actual on-disk config, not a mock."""
    response = client.get("/api/v1/projects")

    assert response.status_code == 200
    assert set(response.json()["projects"]) == {
        "support-refund-bot",
        "ops-cv-extractor",
    }


def test_list_nodes_returns_registered_node_types():
    response = client.get("/api/v1/nodes")

    assert response.status_code == 200
    assert "prompt_comparison" in response.json()["nodes"]
    assert "conversational_memory" in response.json()["nodes"]


@patch("llmops_studio.api.requests.get")
def test_list_models_success(mock_get):
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "models": [{"name": "phi3:latest"}, {"name": "qwen2.5:3b"}]
    }
    mock_get.return_value = mock_response

    response = client.get("/api/v1/models")

    assert response.status_code == 200
    data = response.json()
    assert data["models"] == ["phi3:latest", "qwen2.5:3b"]
    assert "fallback" not in data


@patch("llmops_studio.api.requests.get")
def test_list_models_falls_back_when_ollama_unreachable(mock_get):
    mock_get.side_effect = ConnectionError("connection refused")

    response = client.get("/api/v1/models")

    assert response.status_code == 200
    data = response.json()
    assert data["fallback"] is True
    assert "phi3:latest" in data["models"]


def test_metrics_endpoint_exposes_prometheus_data():
    response = client.get("/metrics")
    assert response.status_code == 200
    assert b"http_requests_total" in response.content
