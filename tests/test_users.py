import pytest

from tests.conftest import TEST_PASSWORD, csrf_token, login


def test_valid_admin_login_and_logout(client):
    assert login(client).status_code == 302
    assert client.get("/academies/").status_code == 200

    token = csrf_token(client, "/academies/")
    response = client.post("/auth/logout", data={"csrf_token": token})
    assert response.status_code == 302
    assert "/auth/login" in response.headers["Location"]
    assert client.get("/academies/").status_code == 302


@pytest.mark.parametrize(
    ("role", "password"),
    [("admin", "wrong-password"), ("unknown", TEST_PASSWORD), ("disabled", TEST_PASSWORD)],
)
def test_failed_login_does_not_grant_access(client, role, password):
    response = login(client, role, password)
    assert response.status_code == 200
    assert b"Login unsuccessful" in response.data
    protected = client.get("/academies/")
    assert protected.status_code == 302
    assert "/auth/login" in protected.headers["Location"]


def test_anonymous_access_and_disabled_registration(client):
    response = client.get("/academies/")
    assert response.status_code == 302
    assert "/auth/login" in response.headers["Location"]
    assert client.get("/auth/register").status_code == 403


@pytest.mark.parametrize("role", ["engineer", "technician"])
@pytest.mark.parametrize("path", ["/academies/", "/academies/create", "/academies/1", "/academies/1/edit"])
def test_non_admin_cannot_access_academy_routes(client, role, path):
    assert login(client, role).status_code == 302
    assert client.get(path).status_code == 403