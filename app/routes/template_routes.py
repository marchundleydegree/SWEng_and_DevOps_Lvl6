import re

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for, abort
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError, OperationalError
from hashlib import sha256
from datetime import datetime, timezone

from app.routes.decorators import admin_required, engineer_required
from app.operations.dhcp_template import FIELDS, LEASE_CHOICES, MAX_ROWS, build_layout, editor_rows, encode_template
from app.operations.dhcp_powershell import render_powershell, resolve_site_plan
from database.dbconfig import db
from database.models import Academy, TemplateVersion



template_bp = Blueprint("template_versions", __name__)


def is_version_conflict(error):
    """Recognise only the unique (type, version) collision, not all integrity errors."""
    original = error.orig
    diagnostics = getattr(original, "diag", None)
    if getattr(diagnostics, "constraint_name", None) == "uq_template_type_version":
        return True
    return (
        "UNIQUE constraint failed: template_versions.template_type, "
        "template_versions.version" in str(original)
    )


@template_bp.route("/")
@login_required
@admin_required
def list_templates():
    templates = db.session.scalars(
        db.select(TemplateVersion).order_by(
            TemplateVersion.template_type, TemplateVersion.version.desc()
        )
    ).all()
    return render_template("read/read_template_versions.html", templates=templates)


def save_new_template(template_type, body_for_revision):
    creator_id = int(current_user.get_id())
    for _ in range(3):
        try:
            latest = db.session.scalar(
                db.select(db.func.max(TemplateVersion.version)).where(
                    TemplateVersion.template_type == template_type
                )
            )
            revision = (latest or 0) + 1
            db.session.add(TemplateVersion(
                template_type=template_type, version=revision,
                body=body_for_revision(revision), creator_id=creator_id, status="draft",
            ))
            db.session.commit()
            return None
        except IntegrityError as error:
            db.session.rollback()
            if not is_version_conflict(error):
                raise
        except OperationalError:
            db.session.rollback()
            current_app.logger.exception("Template creation database operation failed")
            return "Unable to create the draft. Please try again."
    return "Another draft was created at the same time. Please try again."


@template_bp.route("/create", methods=["GET", "POST"])
@login_required
@admin_required
def create_template():
    if request.method == "POST":
        template_type = request.form.get("template_type", "").strip().lower()
        body = request.form.get("body", "")

        if "version" in request.form:
            flash("Version numbers are assigned by the system.", "danger")
            return render_template("create/create_template_version.html"), 400
        
        if len(template_type) > 64 or not re.fullmatch(
            r"[a-z0-9]+(?:-[a-z0-9]+)*", template_type
        ):
            flash("Enter a template type using letters, numbers and hyphens.", "danger")
            return render_template("create/create_template_version.html"), 400

        if template_type == "dhcp":
            flash("Use the structured DHCP editor to create a DHCP draft.", "danger")
            return render_template("create/create_template_version.html"), 400
        
        if not body.strip():
            flash("Enter template content.", "danger")
            return render_template("create/create_template_version.html"), 400

        problem = save_new_template(template_type, lambda revision: body)
        if problem:
            flash(problem, "danger")
            return render_template("create/create_template_version.html"), 503
        flash("Template draft created for peer review.", "success")
        return redirect(url_for("template_versions.list_templates"))        

    return render_template("create/create_template_version.html")


@template_bp.route("/dhcp-builder", methods=["GET", "POST"])
@login_required
@admin_required
def dhcp_builder():
    from app.operations.dhcp_plan import build_scope_plan

    rows = [{"name": "", "start_octet": "", "client_count": "", "lease_days": ""}]
    site_octet = ""
    plan = None
    error = None

    if request.method == "POST":
        site_octet = request.form.get("site_octet", "").strip()
        names = request.form.getlist("scope_name")
        starts = request.form.getlist("start_octet")
        counts = request.form.getlist("client_count")
        leases = request.form.getlist("lease_days")

        try:
            if not (1 <= len(names) <= 20 and len(names) == len(starts) == len(counts) == len(leases)):
                raise ValueError("Supply between 1 and 20 complete scope rows.")

            rows = [
                {"name": name, "start_octet": start, "client_count": count, "lease_days": lease}
                for name, start, count, lease in zip(names, starts, counts, leases)
            ]

            def number(value, label):
                value = value.strip()
                if len(value) > 5 or not value.isascii() or not value.isdecimal():
                    raise ValueError(f"{label} must be a whole number.")
                return int(value)

            requests = [
                {
                    "name": row["name"],
                    "start_octet": number(row["start_octet"], "Starting third octet"),
                    "client_count": number(row["client_count"], "Client addresses"),
                    "lease_days": number(row["lease_days"], "Lease days"),
                }
                for row in rows
            ]
            plan = build_scope_plan(number(site_octet, "Site identifier"), requests)
        except ValueError as exc:
            error = str(exc)

    return render_template(
        "create/dhcp_builder.html", rows=rows, site_octet=site_octet,
        plan=plan, error=error,
    ), 400 if error else 200


def read_dhcp_form():
    columns = [request.form.getlist(field) for field in FIELDS]
    count = len(columns[0])
    if not 1 <= count <= MAX_ROWS or any(len(column) != count for column in columns):
        raise ValueError(f"Supply between 1 and {MAX_ROWS} complete VLAN rows.")
    return [dict(zip(FIELDS, values)) for values in zip(*columns)]


def body_token(body):
    return sha256(body.encode("utf-8")).hexdigest()


def dhcp_record(template_id):
    record = db.session.get(TemplateVersion, template_id)
    if record is None or record.template_type != "dhcp":
        abort(404)
    return record


def show_dhcp_editor(mode, record=None):
    original = record.body if record is not None else ""
    stamp = body_token(original) if record is not None else ""
    template_id = record.id if record is not None else None
    revision = record.version if record is not None else None
    rows = editor_rows(original, revision) if record is not None else [dict.fromkeys(FIELDS, "")]
    if rows is None:
        abort(409, description="This legacy template cannot be edited by the structured editor.")

    errors, groups, problem, status = {}, [], None, 200
    if request.method == "POST":
        try:
            if "version" in request.form or "body" in request.form:
                raise ValueError("Template content and revision are generated by the server.")
            rows = read_dhcp_form()
            layout, groups, errors = build_layout(rows)
            if errors:
                status = 400
            elif record is not None and request.form.get("original_token") != stamp:
                abort(409, description="The template changed. Reload it before saving again.")
            elif mode == "edit":
                replacement = encode_template(layout, revision)
                if replacement != original:
                    try:
                        result = db.session.execute(
                            db.update(TemplateVersion).where(
                                TemplateVersion.id == template_id,
                                TemplateVersion.template_type == "dhcp",
                                TemplateVersion.status == "draft",
                                TemplateVersion.body == original,
                            ).values(body=replacement).execution_options(synchronize_session=False)
                        )
                        if result.rowcount != 1:
                            db.session.rollback()
                            abort(409, description="The draft changed. Reload it before saving again.")
                        db.session.commit()
                    except OperationalError:
                        db.session.rollback()
                        current_app.logger.exception("DHCP template edit failed")
                        problem, status = "Unable to update the draft. Please try again.", 503
            else:
                problem = save_new_template("dhcp", lambda version: encode_template(layout, version))
                if problem:
                    status = 503
            if status == 200:
                flash("DHCP template draft saved.", "success")
                return redirect(url_for("template_versions.list_templates"))
        except ValueError as exc:
            problem, status = str(exc), 400
    elif record is not None:
        _, groups, _ = build_layout(rows)

    return render_template(
        "create/edit_dhcp_template.html", mode=mode, rows=rows, groups=groups,
        errors=errors, problem=problem, stamp=stamp, lease_choices=LEASE_CHOICES,
        max_rows=MAX_ROWS,
    ), status


@template_bp.route("/dhcp/new", methods=["GET", "POST"])
@login_required
@admin_required
def new_dhcp_template():
    return show_dhcp_editor("new")


@template_bp.post("/dhcp/preview")
@login_required
@admin_required
def preview_dhcp_template():
    try:
        _, groups, errors = build_layout(read_dhcp_form())
    except ValueError as exc:
        return {"problem": str(exc)}, 400
    return {
        "errors": errors,
        "html": render_template("create/_dhcp_template_preview.html", groups=groups),
    }, 422 if errors else 200


@template_bp.get("/dhcp/<int:template_id>")
@login_required
@admin_required
def view_dhcp_template(template_id):
    record = dhcp_record(template_id)
    return render_template(
        "read/read_dhcp_template.html", record=record,
        structured=editor_rows(record.body, record.version) is not None,
    )


@template_bp.route("/dhcp/<int:template_id>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def edit_dhcp_template(template_id):
    record = dhcp_record(template_id)
    if record.status != "draft":
        abort(409, description="Only a draft can be edited. Create a revision instead.")
    return show_dhcp_editor("edit", record)


@template_bp.route("/dhcp/<int:template_id>/revise", methods=["GET", "POST"])
@login_required
@admin_required
def revise_dhcp_template(template_id):
    record = dhcp_record(template_id)
    if record.status != "approved":
        abort(409, description="Edit the existing draft instead.")
    return show_dhcp_editor("revise", record)


@template_bp.get("/dhcp/review-queue")
@login_required
@engineer_required
def dhcp_review_queue():
    if not current_user.enabled:
        abort(403)
    drafts = db.session.scalars(
        db.select(TemplateVersion).where(
            TemplateVersion.template_type == "dhcp",
            TemplateVersion.status == "draft",
            TemplateVersion.creator_id != int(current_user.get_id()),
        ).order_by(TemplateVersion.version.desc())
    ).all()
    drafts = [draft for draft in drafts if editor_rows(draft.body, draft.version) is not None]
    return render_template("read/review_dhcp_template.html", drafts=drafts, record=None)


@template_bp.route("/dhcp/<int:template_id>/review", methods=["GET", "POST"])
@login_required
@engineer_required
def review_dhcp_template(template_id):
    record = dhcp_record(template_id)
    reviewer_id = int(current_user.get_id())
    if not current_user.enabled or reviewer_id == record.creator_id:
        abort(403, description="An enabled reviewer other than the creator must approve this template.")
    original = record.body
    if record.status != "draft" or editor_rows(original, record.version) is None:
        abort(409, description="Only structured DHCP drafts can be approved here.")
    stamp = body_token(original)

    if request.method == "POST":
        if request.form.get("original_token") != stamp:
            abort(409, description="The template changed. Reopen it and review the updated JSON.")
        try:
            result = db.session.execute(
                db.update(TemplateVersion).where(
                    TemplateVersion.id == template_id,
                    TemplateVersion.template_type == "dhcp",
                    TemplateVersion.status == "draft",
                    TemplateVersion.creator_id != reviewer_id,
                    TemplateVersion.body == original,
                ).values(
                    status="approved", reviewer_id=reviewer_id,
                    approved_at=datetime.now(timezone.utc),
                ).execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                db.session.rollback()
                abort(409, description="The template changed or was already approved. Reload the review queue.")
            db.session.commit()
        except OperationalError:
            db.session.rollback()
            current_app.logger.exception("DHCP template approval failed")
            abort(503, description="Unable to approve this draft. Reload the review queue and try again.")
        flash("DHCP template revision approved. Site generation is now available to administrators.", "success")
        return redirect(url_for("template_versions.dhcp_review_queue"))

    return render_template("read/review_dhcp_template.html", record=record, stamp=stamp)


@template_bp.route("/dhcp/<int:template_id>/site-preview", methods=["GET", "POST"])
@login_required
@admin_required
def preview_site_dhcp(template_id):
    record = dhcp_record(template_id)
    if (
        record.status != "approved"
        or record.reviewer_id is None
        or record.reviewer_id == record.creator_id
        or record.approved_at is None
        or editor_rows(record.body, record.version) is None
    ):
        abort(409, description="Site generation requires a peer-approved structured DHCP template.")
    academies = db.session.scalars(
        db.select(Academy).where(Academy.enabled.is_(True))
        .order_by(Academy.academy_name, Academy.academy_id)
    ).all()
    selected = request.form.get("academy_id", "")
    academy = next((item for item in academies if str(item.academy_id) == selected), None)
    plan = script = problem = None
    if request.method == "POST":
        if academy is None:
            problem = "Select an enabled academy."
        else:
            try:
                plan = resolve_site_plan(record.body, record.version, academy.second_octet)
                script = render_powershell(plan)
            except ValueError as error:
                plan = None
                problem = str(error)

    return render_template(
        "read/preview_site_dhcp.html", record=record, academies=academies,
        academy=academy, selected=selected, plan=plan, script=script, problem=problem,
    ), 400 if problem else 200