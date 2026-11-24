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


def test_deactivate_confirm_cancel_and_reactivate(client, app):
    assert login(client).status_code == 302
    assert create_academy(client, "Status test", "80").status_code == 302
    original = academy_record(app, 80)
    academy_id = original["id"]
    detail = f"/academies/{academy_id}"
    deactivate = f"{detail}/deactivate"
    reactivate = f"{detail}/reactivate"

    # Opening confirmation and returning to detail do not deactivate it.
    confirmation = client.get(deactivate)
    assert confirmation.status_code == 200
    assert b"Confirm deactivation" in confirmation.data
    assert b"Cancel" in confirmation.data
    assert client.get(detail).status_code == 200
    assert academy_record(app, 80)["enabled"] is True

    token = csrf_token(client, deactivate)
    assert client.post(deactivate, data={"csrf_token": token}).status_code == 302    
    disabled = academy_record(app, 80)
    assert disabled["id"] == academy_id
    assert disabled["octet"] == 80
    assert disabled["enabled"] is False

    # The identifier cannot be reused while the academy is inactive.
    assert create_academy(client, "Duplicate", "80").status_code == 400
    assert academy_record(app, 80)["id"] == academy_id

    token = csrf_token(client, detail)
    response = client.post(reactivate, data={"csrf_token": token})
    assert response.status_code == 303
    assert response.location == detail
    restored = academy_record(app, 80)
    assert restored["id"] == academy_id
    assert restored["octet"] == 80
    assert restored["enabled"] is True


@pytest.mark.parametrize("role", ["engineer", "technician"])
@pytest.mark.parametrize("action", ["deactivate", "reactivate"])
def test_non_admin_cannot_change_academy_status(client, app, role, action):
    from database.dbconfig import db
    from database.models import Academy

    # Prepare the applicable starting state in the isolated database.
    initially_enabled = action == "deactivate"
    with app.app_context():
        academy = Academy(
            academy_name="Permissions test", second_octet=81, enabled=initially_enabled
        )
        db.session.add(academy)
        db.session.commit()
        academy_id = academy.academy_id

    assert login(client, role).status_code == 302
    # The signed-in home page contains the CSRF-protected logout form.
    token = csrf_token(client, "/")
    response = client.post(
        f"/academies/{academy_id}/{action}", data={"csrf_token": token}
    )
    assert response.status_code == 403
    assert academy_record(app, 81)["enabled"] == initially_enabled


@pytest.mark.parametrize("action", ["deactivate", "reactivate"])
def test_anonymous_cannot_change_academy_status(client, app, action):
    from database.dbconfig import db
    from database.models import Academy

    initially_enabled = action == "deactivate"
    with app.app_context():
        academy = Academy(
            academy_name="Anonymous test", second_octet=82, enabled=initially_enabled
        )
        db.session.add(academy)
        db.session.commit()
        academy_id = academy.academy_id

    # Provide a valid token so the test checks authentication, not just CSRF.
    token = csrf_token(client, "/auth/login")
    response = client.post(
        f"/academies/{academy_id}/{action}", data={"csrf_token": token}
    )
    assert response.status_code == 302
    assert "/auth/login" in response.headers["Location"]
    assert academy_record(app, 82)["enabled"] == initially_enabled


@pytest.mark.parametrize("action", ["deactivate", "reactivate"])
def test_status_change_requires_csrf(client, app, action):
    from database.dbconfig import db
    from database.models import Academy

    initially_enabled = action == "deactivate"
    with app.app_context():
        academy = Academy(
            academy_name="CSRF test", second_octet=83, enabled=initially_enabled
        )
        db.session.add(academy)
        db.session.commit()
        academy_id = academy.academy_id

    assert login(client).status_code == 302
    response = client.post(f"/academies/{academy_id}/{action}")
    assert response.status_code == 400
    assert academy_record(app, 83)["enabled"] == initially_enabled


def test_repeated_status_requests_do_not_toggle(client, app):
    assert login(client).status_code == 302
    assert create_academy(client, "Repeat test", "84").status_code == 302
    academy_id = academy_record(app, 84)["id"]
    detail = f"/academies/{academy_id}"
    deactivate = f"{detail}/deactivate"
    reactivate = f"{detail}/reactivate"

    token = csrf_token(client, deactivate)
    assert client.post(deactivate, data={"csrf_token": token}).status_code == 302
    assert client.post(deactivate, data={"csrf_token": token}).status_code == 302
    assert academy_record(app, 84)["enabled"] is False

    token = csrf_token(client, detail)
    for _ in range(2):
        response = client.post(reactivate, data={"csrf_token": token})
        assert response.status_code == 303
        assert response.location == detail
    assert academy_record(app, 84)["enabled"] is True


def test_reactivate_get_does_not_change_state(client, app):
    assert login(client).status_code == 302
    assert create_academy(client, "GET test", "85").status_code == 302
    academy_id = academy_record(app, 85)["id"]
    response = client.get(f"/academies/{academy_id}/reactivate")
    assert response.status_code == 405
    assert academy_record(app, 85)["enabled"] is True


@pytest.mark.parametrize("action", ["deactivate", "reactivate"])
def test_status_change_unknown_academy_returns_404(client, action):
    assert login(client).status_code == 302
    token = csrf_token(client, "/")
    response = client.post(f"/academies/999999/{action}", data={"csrf_token": token})
    assert response.status_code == 404

def test_persisted_academy_identifier_cannot_change_via_orm(client, app):
    from database.dbconfig import db
    from database.models import Academy

    with app.app_context():
        academy = Academy(academy_name="Permanent identifier test", second_octet=90)
        db.session.add(academy)
        db.session.commit()
        academy_id = academy.academy_id

        academy.second_octet = 91
        with pytest.raises(IntegrityError, match="academy identifier is immutable"):
            db.session.commit()
        db.session.rollback()

        db.session.expire_all()
        assert db.session.get(Academy, academy_id).second_octet == 90


def test_persisted_academy_identifier_cannot_change_via_sql(client, app):
    from sqlalchemy import text
    from database.dbconfig import db
    from database.models import Academy

    with app.app_context():
        academy = Academy(academy_name="Direct SQL test", second_octet=90)
        db.session.add(academy)
        db.session.commit()
        academy_id = academy.academy_id

        with pytest.raises(IntegrityError, match="academy identifier is immutable"):
            db.session.execute(
                text("UPDATE academies SET second_octet = :octet WHERE academy_id = :id"),
                {"octet": 91, "id": academy_id},
            )
            db.session.commit()
        db.session.rollback()

        db.session.expire_all()
        assert db.session.get(Academy, academy_id).second_octet == 90


def test_academy_other_fields_and_same_identifier_can_be_updated(client, app):
    from sqlalchemy import text
    from database.dbconfig import db
    from database.models import Academy

    with app.app_context():
        academy = Academy(academy_name="Before", second_octet=90, enabled=True)
        db.session.add(academy)
        db.session.commit()
        academy_id = academy.academy_id

        # Exercise a same-value SQL assignment as well as permitted changes.
        db.session.execute(
            text("UPDATE academies SET second_octet = :octet WHERE academy_id = :id"),
            {"octet": 90, "id": academy_id},
        )
        academy.academy_name = "After"
        academy.enabled = False
        db.session.commit()
        db.session.expire_all()

        stored = db.session.get(Academy, academy_id)
        assert (stored.academy_name, stored.second_octet, stored.enabled) == (
            "After", 90, False
        )