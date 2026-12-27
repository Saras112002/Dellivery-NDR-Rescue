from fastapi.testclient import TestClient

from app.main import app


def test_health_returns_ok():
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_home_page_returns_200_with_the_main_links():
    response = TestClient(app).get("/")
    assert response.status_code == 200
    page = response.text
    assert "Dellivery NDR Rescue" in page
    assert 'href="/console/login"' in page and "/chat/" in page
    assert "POST /api/eval/conversations" in page
    assert "Start a demo chat" in page
    assert 'class="hero"' in page and ">Desk console</a>" in page
