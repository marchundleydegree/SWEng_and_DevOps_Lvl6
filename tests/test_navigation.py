import pytest

from tests.conftest import login


def test_administrator_can_see_and_follow_management_links(client):
    assert login(client).status_code == 302
    home = client.get("/")
    assert home.status_code == 200
    for path in ("/users/", "/academies/", "/template-versions/"):
        assert f'href="{path}"'.encode() in home.data
        assert client.get(path).status_code == 200


def test_user_list_shows_status_without_password_hashes(client, app):
    from database.dbconfig import db
    from database.models import User

    assert login(client).status_code == 302
    with app.app_context():
        user = db.session.scalar(db.select(User).filter_by(email="admin@example.test"))
        password_hash = user.password_hash.encode()

    page = client.get("/users/")
    assert page.status_code == 200
    assert b"admin@example.test" in page.data
    assert b"Enabled" in page.data and b"Disabled" in page.data
    assert password_hash not in page.data


@pytest.mark.parametrize("role", ["engineer", "technician"])
def test_non_admin_cannot_see_management_links_or_access_users(client, role):
    assert login(client, role).status_code == 302
    home = client.get("/")
    for path in ("/users/", "/academies/", "/template-versions/"):
        assert f'href="{path}"'.encode() not in home.data
    assert client.get("/users/").status_code == 403


def test_anonymous_user_is_redirected_from_user_list(client):
    response = client.get("/users/")
    assert response.status_code == 302
    assert "/auth/login" in response.headers["Location"]