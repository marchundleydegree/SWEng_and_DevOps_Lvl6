import pytest
from tests.conftest import csrf_token, login


def builder_post(client, **changes):
    data = {
        "csrf_token": csrf_token(client, "/template-versions/dhcp-builder"),
        "site_octet": "1",
        "scope_name": ["Student"],
        "start_octet": ["12"],
        "client_count": ["1024"],
        "lease_days": ["8"],
    }
    data.update(changes)
    return client.post("/template-versions/dhcp-builder", data=data)


def test_admin_preview_calculates_scopes_without_saving(client, app):
    from database.dbconfig import db
    from database.models import TemplateVersion

    assert login(client).status_code == 302
    response = builder_post(client)
    assert response.status_code == 200
    assert b"10.1.12.0/24" in response.data
    assert b"10.1.16.0/24" in response.data
    assert b"10.1.16.254" in response.data
    assert b"1265" in response.data and b"MHTest.local" in response.data
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(TemplateVersion)) == 0


def test_two_rows_and_dns_exclusions_are_displayed(client):
    assert login(client).status_code == 302
    response = builder_post(
        client, scope_name=["Server", "Student"], start_octet=["1", "12"],
        client_count=["251", "253"], lease_days=["8", "8"],
    )
    assert response.status_code == 200
    assert b"10.1.1.10" in response.data and b"10.1.1.11" in response.data
    assert b"10.1.12.0/24" in response.data


def test_overlapping_rows_are_rejected_and_preserved(client):
    assert login(client).status_code == 302
    response = builder_post(
        client, scope_name=["First", "Second"], start_octet=["12", "13"],
        client_count=["254", "1"], lease_days=["8", "8"],
    )
    assert response.status_code == 400
    assert b"overlaps" in response.data
    assert b'value="First"' in response.data and b'value="Second"' in response.data


def test_mismatched_rows_are_rejected(client):
    assert login(client).status_code == 302
    response = builder_post(client, scope_name=["First", "Second"])
    assert response.status_code == 400
    assert b"complete scope rows" in response.data


@pytest.mark.parametrize("role", ["engineer", "technician"])
def test_non_admin_is_denied_builder(client, role):
    assert login(client, role).status_code == 302
    assert client.get("/template-versions/dhcp-builder").status_code == 403
    token = csrf_token(client, "/")
    assert client.post("/template-versions/dhcp-builder", data={"csrf_token": token}).status_code == 403


def test_missing_csrf_does_not_calculate(client):
    assert login(client).status_code == 302
    assert client.post("/template-versions/dhcp-builder", data={}).status_code == 400


def test_anonymous_is_redirected(client):
    response = client.get("/template-versions/dhcp-builder")
    assert response.status_code == 302
    assert "/auth/login" in response.headers["Location"]