import pytest
from sqlalchemy.exc import IntegrityError

from tests.conftest import academy_record, create_academy, csrf_token, login


@pytest.mark.parametrize("octet", [1, 254])
def test_create_list_and_detail_at_valid_boundaries(client, app, octet):
    assert login(client).status_code == 302
    response = create_academy(client, f"Boundary {octet}", str(octet))
    assert response.status_code == 302

    record = academy_record(app, octet)
    assert record is not None
    assert record["name"] == f"Boundary {octet}"
    listing = client.get("/academies/")
    detail = client.get(f"/academies/{record['id']}")
    assert listing.status_code == 200
    assert detail.status_code == 200
    assert f"Boundary {octet}".encode() in listing.data
    assert f"Boundary {octet}".encode() in detail.data
    assert str(octet).encode() in detail.data


@pytest.mark.parametrize("octet", ["0", "255", "", "1.5", "abc"])
def test_invalid_identifiers_rejected_by_server(client, app, octet):
    from database.dbconfig import db
    from database.models import Academy

    assert login(client).status_code == 302
    response = create_academy(client, "Invalid identifier", octet)
    assert response.status_code == 400
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Academy)) == 0


@pytest.mark.parametrize("name", ["", "   ", "x" * 256])
def test_invalid_names_rejected(client, app, name):
    assert login(client).status_code == 302
    assert create_academy(client, name, "30").status_code == 400
    assert academy_record(app, 30) is None


@pytest.mark.parametrize("enabled", [True, False])
def test_duplicate_identifier_including_disabled_academy(client, app, enabled):
    from database.dbconfig import db
    from database.models import Academy

    with app.app_context():
        db.session.add(Academy(academy_name="Existing", second_octet=20, enabled=enabled))
        db.session.commit()

    assert login(client).status_code == 302
    response = create_academy(client, "Duplicate", "20")
    assert response.status_code == 400
    assert b"already been assigned" in response.data
    with app.app_context():
        records = db.session.scalars(db.select(Academy).filter_by(second_octet=20)).all()
        assert len(records) == 1
        assert records[0].academy_name == "Existing"
        assert records[0].enabled == enabled


def test_edit_name_and_reject_identifier_change(client, app):
    assert login(client).status_code == 302
    assert create_academy(client, "Original", "40").status_code == 302
    record = academy_record(app, 40)
    path = f"/academies/{record['id']}/edit"

    token = csrf_token(client, path)
    response = client.post(path, data={"academy_name": "Updated", "csrf_token": token})
    assert response.status_code == 302
    assert academy_record(app, 40)["name"] == "Updated"

    token = csrf_token(client, path)
    response = client.post(
        path,
        data={"academy_name": "Tampered", "second_octet": "41", "csrf_token": token},
    )
    assert response.status_code == 400
    assert academy_record(app, 40)["name"] == "Updated"
    assert academy_record(app, 41) is None


def test_csrf_missing_token_prevents_creation(client, app):
    assert login(client).status_code == 302
    response = client.post(
        "/academies/create",
        data={"academy_name": "Missing CSRF", "second_octet": "50"},
    )
    assert response.status_code == 400
    assert academy_record(app, 50) is None


def test_html_like_name_is_escaped_in_list_and_detail(client, app):
    assert login(client).status_code == 302
    assert create_academy(client, "<b>Test</b>", "60").status_code == 302
    record = academy_record(app, 60)
    for path in ("/academies/", f"/academies/{record['id']}"):
        response = client.get(path)
        assert response.status_code == 200
        assert b"&lt;b&gt;Test&lt;/b&gt;" in response.data
        assert b"<b>Test</b>" not in response.data


def test_unknown_academy_returns_404(client):
    assert login(client).status_code == 302
    assert client.get("/academies/999999").status_code == 404


@pytest.mark.parametrize("invalid_octet", [0, 255, 70])
def test_database_rejects_out_of_range_and_duplicate(client, app, invalid_octet):
    from database.dbconfig import db
    from database.models import Academy

    with app.app_context():
        db.session.add(Academy(academy_name="Existing", second_octet=70))
        db.session.commit()
        db.session.add(Academy(academy_name="Invalid", second_octet=invalid_octet))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        records = db.session.scalars(db.select(Academy)).all()
        assert len(records) == 1
        assert records[0].second_octet == 70