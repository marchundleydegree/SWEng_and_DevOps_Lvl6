import json

import pytest

from tests.conftest import csrf_token, login


NEW = "/template-versions/dhcp/new"
PREVIEW = "/template-versions/dhcp/preview"
ROW = {"name": "Student", "vlan_id": "128", "client_count": "250",
       "lease_days": "8", "start_octet": ""}
CUSTOM = "10.x.128.10, 10.x.128.20-10.x.128.25"


def test_preview_saves_ranges_and_reopens_editor(client, app):
    from app.operations.dhcp_powershell import render_powershell, resolve_site_plan
    from database.dbconfig import db
    from database.models import TemplateVersion

    assert login(client).status_code == 302
    token = csrf_token(client, NEW)
    form = {**ROW, "csrf_token": token, "change_reason": "Add fictional exclusions",
            "custom_exclusions": CUSTOM}
    preview = client.post(PREVIEW, data=form)
    assert preview.status_code == 200
    assert "499 usable" in preview.json["html"]
    assert "10.x.128.20-10.x.128.25" in preview.json["html"]
    with app.app_context():
        assert db.session.scalar(db.select(TemplateVersion)) is None

    assert client.post(NEW, data=form).status_code == 302
    with app.app_context():
        template = db.session.scalar(db.select(TemplateVersion))
        template_id, body, revision = template.id, template.body, template.version
        assert template.status == "draft"
    assert CUSTOM in client.get(f"/template-versions/dhcp/{template_id}/edit").get_data(as_text=True)
    doc = json.loads(body)
    assert doc["authoring"]["vlans"][0]["custom_exclusions"] == CUSTOM
    plan = resolve_site_plan(body, revision, 8)
    assert plan["scopes"][0]["exclusions"] == [
        ("10.8.128.10", "10.8.128.10"), ("10.8.128.20", "10.8.128.25"),
    ]
    assert plan["scopes"][1]["exclusions"] == []
    assert "-ScopeId '10.8.128.0' -StartRange '10.8.128.20' -EndRange '10.8.128.25'" in render_powershell(plan)


def test_fixed_and_custom_overlap_counts_once(app):
    from app.operations.dhcp_template import build_layout

    layout, preview, errors = build_layout([{
        **ROW, "vlan_id": "1", "client_count": "247",
        "custom_exclusions": "10.x.1.39-10.x.1.41, 10.x.1.40, 10.x.1.10",
    }])
    assert errors == {}
    assert preview[0]["total_leaseable_capacity"] == 247
    assert len(layout["scopes"]) == 1
    assert {(item["start"], item["end"]) for item in layout["scopes"][0]["exclusions"]} == {
        ("10.${SITE_OCTET}.1.10", "10.${SITE_OCTET}.1.11"),
        ("10.${SITE_OCTET}.1.39", "10.${SITE_OCTET}.1.41"),
        ("10.${SITE_OCTET}.1.45", "10.${SITE_OCTET}.1.45"),
    }


@pytest.mark.parametrize(("value", "message"), [
    ("10.8.128.10", "Use 10.x.y.z"),
    ("10.x.128.254", "host of 1-253"),
    ("10.x.128.20-10.x.128.10", "ascending"),
    ("10.x.128.20-10.x.129.10", "within one /24"),
    ("10.x.129.10", "not allocated to this VLAN"),
    ("10.x.128.1-10.x.128.253", "every leaseable host"),
])
def test_rejects_invalid_exclusions(app, value, message):
    from app.operations.dhcp_template import build_layout

    layout, preview, errors = build_layout([{**ROW, "custom_exclusions": value}])
    assert layout is None and preview == []
    assert message in errors[0]


def test_invalid_exclusion_is_not_saved(client, app):
    from database.dbconfig import db
    from database.models import TemplateVersion

    assert login(client).status_code == 302
    token = csrf_token(client, NEW)
    form = {**ROW, "csrf_token": token, "change_reason": "Fictional invalid example",
            "custom_exclusions": "10.x.129.10"}
    preview = client.post(PREVIEW, data=form)
    assert preview.status_code == 422
    assert "not allocated" in preview.json["errors"]["0"]
    assert client.post(NEW, data=form).status_code == 400
    with app.app_context():
        assert db.session.scalar(db.select(TemplateVersion)) is None


def test_exclusions_can_target_an_allocated_second_scope(app):
    from app.operations.dhcp_template import build_layout

    layout, preview, errors = build_layout([{
        **ROW, "client_count": "254", "custom_exclusions": "10.x.129.10",
    }])
    assert errors == {}
    assert preview[0]["total_leaseable_capacity"] == 505
    first, second = layout["scopes"]
    assert first["exclusions"] == []
    assert second["exclusions"] == [{"start": "10.${SITE_OCTET}.129.10", "end": "10.${SITE_OCTET}.129.10"}]


def test_legacy_document_needs_no_rewrite(app):
    from app.operations.dhcp_powershell import resolve_site_plan
    from app.operations.dhcp_template import build_layout, editor_rows, encode_template

    layout, _, errors = build_layout([{**ROW, "vlan_id": "1"}])
    assert errors == {}
    assert "custom_exclusions" not in layout["authoring"]["vlans"][0]
    body = encode_template(layout, 3)
    assert editor_rows(body, 3)[0]["custom_exclusions"] == ""
    assert resolve_site_plan(body, 3, 8)["scopes"][0]["exclusions"] == [
        ("10.8.1.10", "10.8.1.10"), ("10.8.1.11", "10.8.1.11"),
        ("10.8.1.40", "10.8.1.40"), ("10.8.1.45", "10.8.1.45"),
    ]