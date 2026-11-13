def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "healthy"}


def test_homepage_is_accessible_without_login(client):
    assert client.get("/").status_code == 200