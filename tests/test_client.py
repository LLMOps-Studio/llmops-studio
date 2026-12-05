from fastapi.testclient import TestClient

from llmops_studio.app import app

client = TestClient(app)


def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "llmops-studio"}


def test_old_engine_routes_are_gone():
    for path in ("/api/v1/projects", "/api/v1/run-dag", "/api/v1/dashboard"):
        assert client.get(path).status_code == 404


def test_metrics_endpoint_exposes_prometheus_data():
    response = client.get("/metrics")
    assert response.status_code == 200
    assert b"http_requests_total" in response.content
