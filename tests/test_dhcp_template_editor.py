import json

from tests.conftest import csrf_token, login


NEW = "/template-versions/dhcp/new"
PREVIEW = "/template-versions/dhcp/preview"


def form_data(token, **overrides):
    return {
        "csrf_token": token, "name": "Student", "vlan_id": "128",
        "client_count": "500", "lease_days": "8", "start_octet": "",
        "change_reason": "Fictional DHCP regression test", **overrides,
    }


def test_dhcp_preview_save_and_edit(client, app):
    from database.dbconfig import db
    from database.models import TemplateVersion

    assert login(client).status_code == 302
    token = csrf_token(client, NEW)
    preview = client.post(PREVIEW, data=form_data(token))
    assert preview.status_code == 200
    assert "10.x.129.254" in preview.json["html"]
    assert "506 usable" in preview.json["html"]
    with app.app_context():
        assert db.session.scalar(db.select(TemplateVersion)) is None

    assert client.post(NEW, data=form_data(token)).status_code == 302
    with app.app_context():
        row = db.session.scalar(db.select(TemplateVersion))
        template_id = row.id
        from app.routes.template_routes import body_token
        stamp = body_token(row.body, row.change_reason)
        doc = json.loads(row.body)
        assert doc["templateMetadata"]["version"] == "1.0.0"
        assert doc["authoring"]["vlans"][0]["client_count"] == 500
        assert doc["scopes"][1]["gateway"] == "10.${SITE_OCTET}.129.254"
        assert doc["superScopes"][0]["scopeKeys"] == [scope["key"] for scope in doc["scopes"]]

    edit = f"/template-versions/dhcp/{template_id}/edit"
    assert b'value="500"' in client.get(edit).data
    modified = form_data(token, original_token=stamp, client_count="250", start_octet="140")
    assert client.post(edit, data=modified).status_code == 302
    assert client.post(edit, data=modified).status_code == 409
    with app.app_context():
        rows = db.session.scalars(db.select(TemplateVersion)).all()
        assert len(rows) == 1 and rows[0].version == 1
        doc = json.loads(rows[0].body)
        assert not doc["superScopes"]
        assert doc["scopes"][0]["network"] == "10.${SITE_OCTET}.140.0/24"


def test_dhcp_overlap_rejected_by_preview_and_save(client, app):
    from database.dbconfig import db
    from database.models import TemplateVersion

    assert login(client).status_code == 302
    token = csrf_token(client, NEW)
    overlap = form_data(token, name=["Student", "Staff"], vlan_id=["128", "129"],
                        client_count=["500", "100"], lease_days=["8", "8"], start_octet=["", ""])
    preview = client.post(PREVIEW, data=overlap)
    assert preview.status_code == 422
    assert "10.x.129.0/24 overlaps" in preview.json["errors"]["1"]
    assert client.post(NEW, data=overlap).status_code == 400
    with app.app_context():
        assert db.session.scalar(db.select(TemplateVersion)) is None


def test_revising_approved_dhcp_creates_new_draft(client, app):
    from datetime import datetime, timezone

    from app.routes.template_routes import body_token
    from database.dbconfig import db
    from database.models import TemplateVersion, User

    assert login(client).status_code == 302
    token = csrf_token(client, NEW)
    assert client.post(NEW, data=form_data(token)).status_code == 302
    with app.app_context():
        row = db.session.scalar(db.select(TemplateVersion))
        reviewer = db.session.scalar(db.select(User).where(User.id != row.creator_id).order_by(User.id))
        row.status = "approved"
        row.reviewer_id = reviewer.id
        row.approved_at = datetime.now(timezone.utc)
        template_id, original = row.id, row.body
        original_reason = row.change_reason
        db.session.commit()

    fields = form_data(token, original_token=body_token(original, original_reason), client_count="200")
    url = f"/template-versions/dhcp/{template_id}"
    assert client.post(f"{url}/edit", data=fields).status_code == 409
    assert client.post(f"{url}/revise", data=fields).status_code == 302
    with app.app_context():
        old, new = db.session.scalars(db.select(TemplateVersion).order_by(TemplateVersion.version)).all()
        assert old.body == original and old.status == "approved"
        assert new.status == "draft" and new.version == 2
        assert json.loads(new.body)["templateMetadata"]["version"] == "2.0.0"