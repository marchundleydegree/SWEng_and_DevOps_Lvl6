import pytest

from tests.conftest import csrf_token, login


def submit_draft(client, template_type, body="Fictional content", **extra):
    token = csrf_token(client, "/template-versions/create")
    return client.post(
        "/template-versions/create",
        data={"template_type": template_type, "body": body, "csrf_token": token, "change_reason": "Fictional template regression test", **extra},
    )


def test_admin_creates_drafts_with_independent_versions(client, app):
    from database.dbconfig import db
    from database.models import TemplateVersion, User

    assert login(client).status_code == 302
    assert submit_draft(client, "DNS", "  Fictional\ntext  ").status_code == 302
    assert submit_draft(client, "dns").status_code == 302
    assert submit_draft(client, "NTP").status_code == 302
    with app.app_context():
        creator = db.session.scalar(db.select(User).filter_by(email="admin@example.test"))
        rows = db.session.scalars(
            db.select(TemplateVersion).order_by(TemplateVersion.template_type, TemplateVersion.version)
        ).all()
        assert [(row.template_type, row.version, row.status) for row in rows] == [
            ("dns", 1, "draft"), ("dns", 2, "draft"), ("ntp", 1, "draft")
        ]
        assert all(row.creator_id == creator.id and row.reviewer_id is None for row in rows)
        assert rows[0].body == "  Fictional\ntext  "
    page = client.get("/template-versions/")
    assert page.status_code == 200
    assert b"dns" in page.data and b"ntp" in page.data and b"draft" in page.data


@pytest.mark.parametrize(
    ("template_type", "body", "extra"),
    [("", "text", {}), ("bad type!", "text", {}), ("dns", "   ", {}),
     ("dhcp", "text", {"version": "99"})],
)
def test_invalid_or_client_supplied_version_is_rejected(client, app, template_type, body, extra):
    from database.dbconfig import db
    from database.models import TemplateVersion

    assert login(client).status_code == 302
    assert submit_draft(client, template_type, body, **extra).status_code == 400
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(TemplateVersion)) == 0


@pytest.mark.parametrize("role", ["engineer", "technician"])
def test_non_admin_cannot_list_or_create_templates(client, app, role):
    from database.dbconfig import db
    from database.models import TemplateVersion

    assert login(client, role).status_code == 302
    assert client.get("/template-versions/").status_code == 403
    assert client.get("/template-versions/create").status_code == 403
    token = csrf_token(client, "/")
    response = client.post(
        "/template-versions/create",
        data={"template_type": "dns", "body": "Fictional", "csrf_token": token},
    )
    assert response.status_code == 403
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(TemplateVersion)) == 0


def test_anonymous_access_is_redirected(client):
    assert client.get("/template-versions/").status_code == 302
    assert client.get("/template-versions/create").status_code == 302


def test_missing_csrf_cannot_create_a_draft(client, app):
    from database.dbconfig import db
    from database.models import TemplateVersion

    assert login(client).status_code == 302
    response = client.post(
        "/template-versions/create", data={"template_type": "dns", "body": "Fictional"}
    )
    assert response.status_code == 400
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(TemplateVersion)) == 0