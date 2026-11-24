import pytest

from tests.conftest import create_academy, csrf_token, login


VLAN_ROWS = [
    {"name": "Student's devices", "vlan_id": "128", "client_count": "500",
     "lease_days": "8", "start_octet": ""},
    {"name": "Servers", "vlan_id": "1", "client_count": "200",
     "lease_days": "30", "start_octet": ""},
]


def test_saved_layout_resolves_per_site_and_renders_new_scopes_only(app):
    from app.operations.dhcp_powershell import render_powershell, resolve_site_plan
    from app.operations.dhcp_template import build_layout, encode_template


    layout, _, errors = build_layout(VLAN_ROWS)
    assert not errors
    body = encode_template(layout, 1)
    plan = resolve_site_plan(body, 1, 8)
    assert [scope["gateway"] for scope in plan["scopes"]] == [
        "10.8.128.254", "10.8.129.254", "10.8.1.254",
    ]
    assert resolve_site_plan(body, 1, 42)["scopes"][0]["gateway"] == "10.42.128.254"
    assert "${SITE_OCTET}" in body
    script = render_powershell(plan)
    assert "${SITE_OCTET}" not in script
    assert script.index("Get-DhcpServerv4Scope") < script.index("Add-DhcpServerv4Scope")
    assert script.count("-State InActive") == 3
    assert script.count("Add-DhcpServerv4ExclusionRange") == 4
    assert "-StartRange '10.8.1.40' -EndRange '10.8.1.40'" in script
    assert "-Router '10.8.129.254' -DnsServer '10.8.1.10', '10.8.1.11'" in script
    assert "-Name 'Student''s devices 1'" in script
    assert "-SuperscopeName 'site-8-vlan-128' -ScopeId '10.8.128.0', '10.8.129.0'" in script
    assert "-Force" not in script and "Remove-Dhcp" not in script
    with pytest.raises(ValueError, match="structured DHCP draft"):
        resolve_site_plan("legacy text", 1, 8)


def test_site_preview_uses_enabled_academy_record(client, app):
    from app.routes.template_routes import body_token
    from database.dbconfig import db
    from database.models import Academy, TemplateVersion

    assert login(client).status_code == 302
    assert create_academy(client, "Fictional academy", "8").status_code == 302
    new = "/template-versions/dhcp/new"
    token = csrf_token(client, new)
    assert client.post(new, data={
        **VLAN_ROWS[0], "csrf_token": token,
        "change_reason": "Fictional site preview regression test",
    }).status_code == 302
    with app.app_context():
        academy_id = db.session.scalar(db.select(Academy)).academy_id
        draft = db.session.scalar(db.select(TemplateVersion))
        draft_id, body_before = draft.id, draft.body
        stamp = body_token(draft.body, draft.change_reason)

    preview = f"/template-versions/dhcp/{draft_id}/site-preview"
    form = {"academy_id": str(academy_id), "csrf_token": token}
    response = client.post(preview, data=form)
    assert response.status_code == 409
    assert b"Site generation requires a peer-approved structured DHCP template." in response.data
    assert b"Add-DhcpServerv4Scope" not in response.data

    logout_token = csrf_token(client, "/")
    assert client.post("/auth/logout", data={"csrf_token": logout_token}).status_code == 302

    assert login(client, "engineer").status_code == 302
    review = f"/template-versions/dhcp/{draft_id}/review"
    reviewer_token = csrf_token(client, review)
    response = client.post(review, data={
        "csrf_token": reviewer_token, "original_token": stamp, "decision": "approve",
    })
    assert response.status_code == 302

    logout_token = csrf_token(client, "/")
    assert client.post("/auth/logout", data={"csrf_token": logout_token}).status_code == 302
    assert login(client, "admin").status_code == 302
    form["csrf_token"] = csrf_token(client, preview)

    response = client.post(preview, data=form)
    assert response.status_code == 200
    assert b"10.8.129.254" in response.data
    assert b"DRAFT SITE CONFIGURATION" in response.data
    with app.app_context():
        approved = db.session.get(TemplateVersion, draft_id)
        assert approved.status == "approved"
        assert approved.reviewer_id is not None and approved.reviewer_id != approved.creator_id
        assert approved.body == body_before
        db.session.get(Academy, academy_id).enabled = False
        db.session.commit()

    response = client.post(preview, data=form)
    assert response.status_code == 400
    assert b"Select an enabled academy" in response.data
    assert b"Add-DhcpServerv4Scope" not in response.data