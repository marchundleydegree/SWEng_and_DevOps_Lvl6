import re, json

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for, abort, Response
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import aliased, load_only
from hashlib import sha256
from datetime import datetime, timezone
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import text


from app.routes.decorators import admin_required, engineer_required, role_required
from app.operations.dhcp_template import FIELDS, LEASE_CHOICES, MAX_ROWS, build_layout, editor_rows, encode_template
from app.operations.dhcp_powershell import render_powershell, resolve_site_plan
from app.operations.template_retention import plan_template_deletion
from database.dbconfig import db
from database.models import Academy, Configuration, TemplateVersion, User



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


def display_utc(value):
    if value is None:
        return "—"
    if value.utcoffset() is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def read_change_reason():
    reason = request.form.get("change_reason", "").strip()
    if not 1 <= len(reason) <= 240 or not reason.isprintable():
        raise ValueError("Enter an update or creation reason of 1–240 characters on one line.")
    return reason


@template_bp.route("/")
@login_required
@admin_required
def list_templates():
    templates = db.session.scalars(
        db.select(TemplateVersion).order_by(
            TemplateVersion.template_type, TemplateVersion.version.desc(),
        )
    ).all()
    ids = {item.creator_id for item in templates}
    ids.update(item.reviewer_id for item in templates if item.reviewer_id is not None)
    emails = dict(db.session.execute(
        db.select(User.id, User.email).where(User.id.in_(ids))
    ).all())
    from app.operations.template_retention import legacy_template_candidates
    deletion_candidates = set()
    for type_key in {row.template_type for row in templates}:
        try:
            deletion_candidates.update(legacy_template_candidates(templates, template_type=type_key))
        except ValueError:
            current_app.logger.warning("Cannot assess template deletion for type %s", type_key)
    return render_template(
        "read/read_template_versions.html", templates=templates,
        emails=emails, display_utc=display_utc,
        deletion_candidates=deletion_candidates
    )

def lock_template_workflow():
    # SQLITE has no table-level lock here. The UPDATE matches no rows but requests
    # a write transaction before checking template state
    dialect = db.session.get_bind().dialect.name
    if dialect == "postgresql":
        db.session.execute(text("LOCK TABLE template_versions IN SHARE ROW EXCLUSIVE MODE"))
    elif dialect == "sqlite":
        db.session.execute(text("UPDATE template_versions SET id = id WHERE 1 = 0"))
    else:
        raise ValueError("Template workflow locking is not supported on this database")


@template_bp.route("/<int:template_id>/delete", methods=["GET", "POST"])
@login_required
@admin_required
def delete_legacy_template(template_id):
    if not is_enabled_role(current_user, "admin"):
        abort(403)
    signer = URLSafeTimedSerializer(current_app.secret_key, salt="legacy-template-delete")
    submitting = request.method == "POST"
    try:
        if submitting:
            lock_template_workflow()
        history = db.session.scalars(db.select(TemplateVersion).options(load_only(
            TemplateVersion.id, TemplateVersion.template_type, TemplateVersion.version,
            TemplateVersion.status, TemplateVersion.corrects_template_id,
        )).execution_options(populate_existing=True)).all()
        by_id = {row.id: row for row in history}
        selected = by_id.get(template_id)
        if selected is None:
            db.session.rollback()
            abort(409 if submitting else 404)
        batch = plan_template_deletion(
            history, template_type=selected.template_type, candidate_id=template_id,
        )
        members = [by_id[row_id] for row_id in batch]
        expected = {
            "admin": current_user.id, "selected": template_id,
            "type": selected.template_type,
            "batch": [[row.id, row.version, row.status, row.corrects_template_id]
                      for row in members],
        }
        if not submitting:
            return render_template("update/confirm_delete_template.html", members=members,
                                   token=signer.dumps(expected))

        try:
            confirmed = signer.loads(request.form.get("batch_token", ""), max_age=600)
        except BadSignature:
            confirmed = None
        if confirmed != expected:
            db.session.rollback()
            flash("The confirmation expired or the batch changed. Review it again.", "warning")
            return redirect(url_for("template_versions.delete_legacy_template",
                                    template_id=template_id), code=303)

        configs = db.session.scalars(db.select(Configuration).options(load_only(
            Configuration.id, Configuration.template_id, Configuration.provenance,
        )).where(Configuration.template_id.in_(batch))).all()
        for config in configs:
            source = by_id[config.template_id]
            snapshot = config.provenance
            if not isinstance(snapshot, dict) or (
                snapshot.get("template_id"), snapshot.get("template_type"),
                snapshot.get("template_version"),
            ) != (source.id, source.template_type, source.version):
                raise ValueError("A generated configuration lacks matching source provenance")
        for config in configs:
            config.template_id = None
        db.session.flush()
        for member in members:
            db.session.delete(member)
            db.session.flush()  # Child first for the restrictive self-reference.
        db.session.commit()
    except ValueError as error:
        db.session.rollback()
        abort(409, description=str(error))
    except (IntegrityError, OperationalError):
        db.session.rollback()
        current_app.logger.exception("Legacy template deletion did not complete")
        abort(409, description="Nothing was deleted. Reopen the template list and retry.")
    flash(f"Deleted {len(batch)} template revision(s). Generated configurations were kept.", "success")
    return redirect(url_for("template_versions.list_templates"), code=303)


def save_new_template(template_type, body_for_revision, change_reason, * , corrects_template_id=None):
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
                change_reason=change_reason,
                corrects_template_id=corrects_template_id,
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

        try:
            change_reason = read_change_reason()
        except ValueError as error:
            flash(str(error), "danger")
            return render_template("create/create_template_version.html"), 400
        problem = save_new_template(template_type, lambda revision: body, change_reason)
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
    if 1 <= count <= MAX_ROWS and "custom_exclusions" not in request.form:
        columns[FIELDS.index("custom_exclusions")] = [""] * count
    if not 1 <= count <= MAX_ROWS or any(len(column) != count for column in columns):
        raise ValueError(f"Supply between 1 and {MAX_ROWS} complete VLAN rows.")
    return [dict(zip(FIELDS, values)) for values in zip(*columns)]


def body_token(body, change_reason=None):
    snapshot = json.dumps([body, change_reason], ensure_ascii=False, separators=(",", ":"))
    return sha256(snapshot.encode("utf-8")).hexdigest()


def dhcp_record(template_id):
    record = db.session.get(TemplateVersion, template_id)
    if record is None or record.template_type != "dhcp":
        abort(404)
    return record


def correction_source(record):
    if record.corrects_template_id is None:
        return None
    return dhcp_record(record.corrects_template_id)

@template_bp.route("/dhcp/<int:template_id>/correct", methods=["GET", "POST"])
@login_required
@admin_required
def correct_dhcp_template(template_id):
    record = dhcp_record(template_id)
    if record.status != "rejected":
        abort(409, description="A correction must start from a rejected template revision.")
    return show_dhcp_editor("correct", record)


def show_dhcp_editor(mode, record=None):
    original = record.body if record is not None else ""
    original_reason = record.change_reason if record is not None else None
    stamp = body_token(original, original_reason) if record is not None else ""
    change_reason = (original_reason or "") if mode == "edit" else ""
    template_id = record.id if record is not None else None
    revision = record.version if record is not None else None
    rows = editor_rows(original, revision) if record is not None else [dict.fromkeys(FIELDS, "")]
    if rows is None:
        abort(409, description="This legacy template cannot be edited by the structured editor.")

    errors, groups, problem, status = {}, [], None, 200
    if request.method == "POST":
        change_reason = request.form.get("change_reason", "")
        try:
            if "version" in request.form or "body" in request.form:
                raise ValueError("Template content and revision are generated by the server.")
            rows = read_dhcp_form()
            layout, groups, errors = build_layout(rows)
            if not errors:
                change_reason = read_change_reason()
            if errors:
                status = 400
            elif record is not None and request.form.get("original_token") != stamp:
                abort(409, description="The template changed. Reload it before saving again.")
            elif mode == "edit":
                replacement = encode_template(layout, revision)
                if replacement != original or change_reason != original_reason:
                    try:
                        result = db.session.execute(
                            db.update(TemplateVersion).where(
                                TemplateVersion.id == template_id,
                                TemplateVersion.template_type == "dhcp",
                                TemplateVersion.status == "draft",
                                TemplateVersion.body == original,
                                TemplateVersion.change_reason == original_reason,
                            ).values(body=replacement, change_reason=change_reason)
                            .execution_options(synchronize_session=False)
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
                problem = save_new_template(
                    "dhcp", lambda version: encode_template(layout, version), change_reason,
                    corrects_template_id=template_id if mode == "correct" else None,
                )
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
        max_rows=MAX_ROWS, change_reason=change_reason, source=(record if mode == "correct" 
                                                                            else correction_source(record) if record is not None 
                                                                            else None),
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
@engineer_required
def view_dhcp_template(template_id):
    if not current_user.enabled:
        abort(403)
    record = dhcp_record(template_id)
    reviewer = (
        db.session.get(User, record.reviewer_id)
        if record.status == "rejected" and record.reviewer_id is not None
        else None
    )
    return render_template(
        "read/read_dhcp_template.html", record=record,
        structured=editor_rows(record.body, record.version) is not None,
        source_is_current=dhcp_source_is_current(record.id),
        source=correction_source(record),
        display_utc=display_utc,
        reviewer_email=reviewer.email if reviewer else None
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


def eligible_dhcp_reviews(user):
    if not user.is_authenticated or not user.enabled or user.role not in {"admin", "engineer"}:
        return []
    drafts = db.session.scalars(
        db.select(TemplateVersion).where(
            TemplateVersion.template_type == "dhcp",
            TemplateVersion.status == "draft",
            TemplateVersion.creator_id != user.id,
        ).order_by(TemplateVersion.version.desc())
    ).all()
    return [draft for draft in drafts if editor_rows(draft.body, draft.version) is not None]


@template_bp.get("/dhcp/review-queue")
@login_required
@engineer_required
def dhcp_review_queue():
    if not current_user.enabled:
        abort(403)
    return render_template(
        "read/review_dhcp_template.html", drafts=eligible_dhcp_reviews(current_user), record=None,
    )


@template_bp.route("/dhcp/<int:template_id>/review", methods=["GET", "POST"])
@login_required
@engineer_required
def review_dhcp_template(template_id):
    record = dhcp_record(template_id)
    reviewer_id = int(current_user.get_id())
    if not current_user.enabled or reviewer_id == record.creator_id:
        abort(403, description="An enabled reviewer other than the creator must approve this template.")
    original = record.body
    original_reason = record.change_reason
    if record.status != "draft" or editor_rows(original, record.version) is None:
        abort(409, description="Only structured DHCP drafts can be approved here.")
    stamp = body_token(original, original_reason)

    if request.method == "POST":
        if request.form.get("original_token") != stamp:
            abort(409, description="The template changed. Reopen it and review the updated JSON.")

        action = request.form.get("decision")
        if action not in {"approve", "reject"}:
            abort(400, description="Choose Approve or Reject.")
        reason = request.form.get("rejection_reason", "").strip()
        if action == "reject" and (not 1 <= len(reason) <= 500 or not reason.isprintable()):
            return render_template(
                "read/review_dhcp_template.html", record=record, stamp=stamp,
                source=correction_source(record),
                decision_error="Enter a rejection reason of 1–500 characters on one line.",
                rejection_reason=reason[:500],
            ), 400
        now = datetime.now(timezone.utc)
        try:
            lock_template_workflow()
            result = db.session.execute(
                db.update(TemplateVersion).where(
                    TemplateVersion.id == template_id,
                    TemplateVersion.template_type == "dhcp",
                    TemplateVersion.status == "draft",
                    TemplateVersion.creator_id != reviewer_id,
                    TemplateVersion.body == original,
                    TemplateVersion.change_reason == original_reason,
                ).values(
                    status="approved" if action == "approve" else "rejected",
                    reviewer_id=reviewer_id,
                    approved_at=now if action == "approve" else None,
                    rejected_at=now if action == "reject" else None,
                    rejection_reason=reason if action == "reject" else None,
                ).execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                db.session.rollback()
                abort(409, description="The template changed or was already reviewed. Reload the review queue.")

            queued = 0
            if action == "approve":
                newer_approvals = db.session.execute(
                    db.select(TemplateVersion.body, TemplateVersion.version).where(
                        TemplateVersion.template_type == "dhcp",
                        TemplateVersion.status == "approved",
                        TemplateVersion.version > record.version,
                    )
                ).all()
                if any(editor_rows(body, version) is not None
                       for body, version in newer_approvals):
                    db.session.rollback()
                    abort(409, description="A newer DHCP revision is already approved. Review the latest revision before making a correction.")
                queued = queue_dhcp_template_configurations(record, reviewer_id)

            db.session.commit()
        except ValueError:
            db.session.rollback()
            current_app.logger.warning("DHCP approval could not generate the full batch for template %s", template_id)
            abort(409, description="Could not generate configurations for all enabled academies. No approval or configurations were saved.")
        except (IntegrityError, OperationalError):
            db.session.rollback()
            current_app.logger.exception("DHCP template decision could not be saved")
            abort(503, description="The template decision could not be saved. Reload the review queue and retry.")

        if action == "approve":
            flash(f"DHCP revision approved. {queued} pending site configuration(s) queued for review.", "success")
        else:
            flash("DHCP template revision rejected. The reason is recorded on its detail page.", "success")
        return redirect(url_for("template_versions.dhcp_review_queue"))

    return render_template("read/review_dhcp_template.html", record=record, stamp=stamp, source=correction_source(record))


def site_preview_snapshot(record, academy, script):
    provenance = {
        "academy_id": academy.academy_id,
        "academy_name": academy.academy_name,
        "site_octet": academy.second_octet,
        "template_id": record.id,
        "template_type": record.template_type,
        "template_version": record.version,
        "template_author_id": record.creator_id,
        "template_change_reason": record.change_reason,
        "template_body_sha256": sha256(record.body.encode("utf-8")).hexdigest(),
    }
    snapshot = json.dumps([provenance, script], sort_keys=True, ensure_ascii=False)
    return provenance, sha256(snapshot.encode("utf-8")).hexdigest()


def add_pending_dhcp_configuration(record, academy, approver_id, *, trigger, triggered_by_id):
    plan = resolve_site_plan(record.body, record.version, academy.second_octet)
    script = render_powershell(plan)
    provenance, _ = site_preview_snapshot(record, academy, script)
    provenance.update(
        generation_trigger=trigger,
        generation_triggered_by_id=triggered_by_id,
        template_approver_id=approver_id,
    )
    db.session.add(Configuration(
        academy_id=academy.academy_id,
        template_id=record.id,
        submitter_id=record.creator_id,
        status="pending",
        provenance=provenance,
        output_text=script,
    ))


def queue_dhcp_template_configurations(record, approver_id):
    academies = db.session.scalars(
        db.select(Academy).where(Academy.enabled.is_(True))
        .order_by(Academy.academy_id)
    ).all()
    existing_academy_ids = set(db.session.scalars(
        db.select(Configuration.academy_id)
        .where(Configuration.template_id == record.id)
    ).all())
    queued = 0
    for academy in academies:
        if academy.academy_id not in existing_academy_ids:
            add_pending_dhcp_configuration(
                record, academy, approver_id,
                trigger="template_approval", triggered_by_id=approver_id,
            )
            queued += 1
    return queued


def queue_dhcp_reactivation_catchup(academy, admin_id):
    revisions = db.session.scalars(
        db.select(TemplateVersion).where(
            TemplateVersion.template_type == "dhcp",
            TemplateVersion.status == "approved",
            TemplateVersion.reviewer_id.is_not(None),
            TemplateVersion.reviewer_id != TemplateVersion.creator_id,
            TemplateVersion.approved_at.is_not(None),
        ).order_by(TemplateVersion.version.desc())
    ).all()
    current = next(
        (record for record in revisions if editor_rows(record.body, record.version) is not None),
        None,
    )
    if current is None:
        return "no_template", None

    existing_id = db.session.scalar(
        db.select(Configuration.id).where(
            Configuration.academy_id == academy.academy_id,
            Configuration.template_id == current.id,
        ).limit(1)
    )
    if existing_id is not None:
        return "existing", current.version

    add_pending_dhcp_configuration(
        current, academy, current.reviewer_id,
        trigger="academy_reactivation", triggered_by_id=admin_id,
    )
    return "queued", current.version

@template_bp.route("/dhcp/<int:template_id>/site-preview", methods=["GET", "POST"])
@login_required
@admin_required
def preview_site_dhcp(template_id):
    if not current_user.enabled:
        abort(403)
    record = dhcp_record(template_id)
    if (
        record.status != "approved"
        or record.reviewer_id is None
        or record.reviewer_id == record.creator_id
        or record.approved_at is None
        or editor_rows(record.body, record.version) is None
    ):
        abort(409, description="Site generation requires a peer-approved structured DHCP template.")
        if not dhcp_source_is_current(record.id):
            abort(409, description="Use the current approved DHCP revision to generate a configuration.")
    academies = db.session.scalars(
        db.select(Academy).where(Academy.enabled.is_(True))
        .order_by(Academy.academy_name, Academy.academy_id)
    ).all()
    selected = request.form.get("academy_id", "")
    academy = next((item for item in academies if str(item.academy_id) == selected), None)
    plan = script = problem = preview_stamp = None
    if request.method == "POST":
        if academy is None:
            problem = "Select an enabled academy."
        else:
            try:
                plan = resolve_site_plan(record.body, record.version, academy.second_octet)
                script = render_powershell(plan)
                provenance, preview_stamp = site_preview_snapshot(record, academy, script)
            except ValueError as error:
                plan = None
                problem = str(error)

        if request.form.get("intent") == "save":
            if problem or preview_stamp is None:
                abort(400, description=problem or "Generate a valid site preview first.")
            if request.form.get("preview_stamp") != preview_stamp:
                abort(409, description="The site preview changed. Generate it again before saving.")
            candidate = Configuration(
                academy_id=academy.academy_id, template_id=record.id,
                submitter_id=current_user.id, status="pending",
                provenance=provenance, output_text=script,
            )
            try:
                lock_template_workflow()
                if not dhcp_source_is_current(record.id):
                    db.session.rollback()
                    abort(409, description="The template has been superceded. Re-open the current revision.")
                db.session.add(candidate)
                db.session.flush()
                candidate_id = candidate.id
                db.session.commit()
            except (IntegrityError, OperationalError):
                db.session.rollback()
                current_app.logger.exception("Failed to save pending configuration")
                abort(503, description="Configuration could not be saved. Generate a fresh preview and retry.")
            flash("Site configuration saved. Pending independent review.", "success")
            return redirect(url_for(
                "template_versions.view_configuration", configuration_id=candidate_id,
            ), code=303)

    return render_template(
        "read/preview_site_dhcp.html", record=record, academies=academies,
        academy=academy, selected=selected, plan=plan, script=script,
        problem=problem, preview_stamp=preview_stamp,
    ), 400 if problem else 200


def is_enabled_role(user, *roles):
    return user.is_authenticated and user.enabled and user.role in roles

# A newer template approval blocks the review of an older pending candidate
# It does not replace the technician release until a newer configuration has been approved
def is_current_release():
    newer = aliased(Configuration)
    return (Configuration.status == "approved") & ~db.select(newer.id).where(
        newer.academy_id == Configuration.academy_id,
        newer.provenance["template_type"].as_string() == Configuration.provenance["template_type"].as_string(),
        newer.id > Configuration.id,
        newer.status == "approved",
    ).correlate(Configuration).exists()


def current_dhcp_source(template_id=Configuration.template_id):
    source = aliased(TemplateVersion)
    newer = aliased(TemplateVersion)
    newer_approval = db.select(newer.id).where(
        newer.template_type == source.template_type,
        newer.status == "approved",
        newer.version > source.version,
    ).correlate(source).exists()
    return db.select(source.id).where(
        source.id == template_id,
        source.template_type == "dhcp",
        source.status == "approved",
        ~newer_approval,
    ).correlate(Configuration).exists()


def dhcp_source_is_current(template_id):
    return bool(db.session.scalar(db.select(current_dhcp_source(template_id))))


def eligible_configuration_reviews(user):
    if not is_enabled_role(user, "admin", "engineer"):
        return []
    return db.session.scalars(db.select(Configuration).options(
        load_only(Configuration.id, Configuration.academy_id, Configuration.created_at),
    ).join(Academy, Academy.academy_id == Configuration.academy_id).where(
        Configuration.status == "pending", Configuration.submitter_id != user.id,
        Academy.enabled.is_(True), current_dhcp_source(),
    ).order_by(Configuration.created_at.desc(), Configuration.id.desc())).all()


def outstanding_technician_work(user):
    if not is_enabled_role(user, "technician"):
        return []
    return db.session.scalars(db.select(Configuration).options(
        load_only(Configuration.id, Configuration.provenance, Configuration.decided_at),
    ).join(Academy, Academy.academy_id == Configuration.academy_id).where(
        Academy.enabled.is_(True), is_current_release(), Configuration.applied_at.is_(None),
    ).order_by(Configuration.decided_at.desc(), Configuration.id.desc())).all()


def technician_release(configuration_id):
    row = db.session.scalar(db.select(Configuration).join(
        Academy, Academy.academy_id == Configuration.academy_id,
    ).where(Configuration.id == configuration_id, Academy.enabled.is_(True), is_current_release()))
    if row is None:
        abort(404)
    return row


def lock_enabled_academy(academy_id):
    # Serialize decisions and application confirmations for the same academy.
    # This does not change its enabled flag or permanent site identifier.
    updated = db.session.execute(db.update(Academy).where(
        Academy.academy_id == academy_id, Academy.enabled.is_(True),
    ).values(enabled=Academy.enabled).execution_options(synchronize_session=False))
    if updated.rowcount != 1:
        db.session.rollback()
        abort(409, description="This academy is no longer enabled.")


@template_bp.get("/configurations/<int:configuration_id>")
@login_required
def view_configuration(configuration_id):
    if is_enabled_role(current_user, "admin", "engineer"):
        candidate = db.get_or_404(Configuration, configuration_id)
    elif is_enabled_role(current_user, "technician"):
        candidate = technician_release(configuration_id)
    else:
        abort(403)
    academy = db.get_or_404(Academy, candidate.academy_id)
    actor_ids = {candidate.submitter_id, candidate.reviewer_id, candidate.applied_by_id}
    actor_ids.discard(None)
    actor_labels = dict(db.session.execute(
        db.select(User.id, User.email).where(User.id.in_(actor_ids))
    ).all())
    return render_template(
        "read/read_configuration.html", candidate=candidate,
        academy_enabled=academy.enabled, display_utc=display_utc,
        source_is_current=(candidate.status == "pending" and dhcp_source_is_current(candidate.template_id)),
        actor_labels=actor_labels,
    )



def approve_output_header(output_text):
    draft = "# DRAFT SITE CONFIGURATION - not approved for technician release"
    approved = "# APPROVED SITE CONFIGURATION - reviewed for technician release"
    first_line, separator, remainder = output_text.partition("\n")
    if first_line == draft:
        return approved + separator + remainder
    if first_line == draft + "\r":
        return approved + "\r" + separator + remainder
    return output_text

@template_bp.post("/configurations/<int:configuration_id>/decision")
@login_required
@engineer_required
def decide_configuration(configuration_id):
    if not current_user.enabled:
        abort(403)
    candidate = db.get_or_404(Configuration, configuration_id)
    if candidate.submitter_id == current_user.id:
        abort(403, description="A different user must review this configuration.")
    decision = request.form.get("decision")
    if decision not in {"approved", "rejected"}:
        abort(400, description="Choose Approve or Reject.")
    reason = request.form.get("rejection_reason", "").strip() if decision == "rejected" else None
    if decision == "rejected" and (not 1 <= len(reason) <= 240 or not reason.isprintable()):
        abort(400, description="Enter a one-line rejection reason of 1–240 characters.")
    original_output = candidate.output_text
    final_output = approve_output_header(original_output) if decision == "approved" else original_output
    try:
        lock_template_workflow()
        if not dhcp_source_is_current(candidate.template_id):
           db.session.rollback()
           abort(409, description="This configuration's source is superseded or archived. Reload Actions.")
        lock_enabled_academy(candidate.academy_id)
        result = db.session.execute(db.update(Configuration).where(
            Configuration.id == configuration_id,
            Configuration.status == "pending",
            Configuration.submitter_id != current_user.id,
            Configuration.output_text == original_output,
            current_dhcp_source(),
        ).values(
            status=decision, reviewer_id=current_user.id,
            decided_at=datetime.now(timezone.utc), rejection_reason=reason,
            output_text=final_output,
        ).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            db.session.rollback()
            abort(409, description="This configuration has already been reviewed.")
        db.session.commit()
    except (IntegrityError, OperationalError):
        db.session.rollback()
        current_app.logger.exception("Configuration decision could not be saved")
        abort(503, description="Reload the configuration and try again.")
    flash(f"Configuration {decision}.", "success")
    return redirect(url_for("template_versions.view_configuration", configuration_id=configuration_id), code=303)


@template_bp.get("/configurations/<int:configuration_id>/download")
@login_required
@role_required(["technician"])
def download_configuration(configuration_id):
    if not current_user.enabled:
        abort(403)
    candidate = technician_release(configuration_id)
    return Response(candidate.output_text.encode("utf-8"), content_type="text/plain; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="configuration-{candidate.id}.ps1"',
        "Cache-Control": "no-store",
    })


@template_bp.post("/configurations/<int:configuration_id>/applied")
@login_required
@role_required(["technician"])
def mark_configuration_applied(configuration_id):
    if not current_user.enabled:
        abort(403)
    if request.form.get("applied_confirmed") != "yes":
        abort(400, description="Confirm that you applied this configuration version.")
    candidate = technician_release(configuration_id)
    try:
        lock_enabled_academy(candidate.academy_id)
        result = db.session.execute(db.update(Configuration).where(
            Configuration.id == configuration_id, is_current_release(), Configuration.applied_at.is_(None),
        ).values(applied_by_id=current_user.id, applied_at=datetime.now(timezone.utc))
        .execution_options(synchronize_session=False))
        if result.rowcount != 1:
            db.session.rollback()
            abort(409, description="This version is no longer outstanding. Reload your work list.")
        db.session.commit()
    except (IntegrityError, OperationalError):
        db.session.rollback()
        current_app.logger.exception("Application confirmation could not be saved")
        abort(503, description="Reload the work list before retrying.")
    flash("Configuration marked applied.", "success")
    return redirect(url_for("generic.show_mainpage"), code=303)


@template_bp.get("/configurations/status")
@login_required
def configuration_status_board():
    if not current_user.enabled:
        abort(403)

    can_open_any_configuration = is_enabled_role(current_user, "admin", "engineer")
    is_technician = is_enabled_role(current_user, "technician")

    template_columns = [
        TemplateVersion.id, TemplateVersion.template_type, TemplateVersion.version,
        TemplateVersion.status, TemplateVersion.created_at, TemplateVersion.approved_at,
        TemplateVersion.change_reason,
    ]
    if hasattr(TemplateVersion, "rejected_at"):
        template_columns.append(TemplateVersion.rejected_at)

    templates = {
        row["id"]: dict(row)
        for row in db.session.execute(db.select(*template_columns)).mappings()
    }
    configurations = db.session.execute(db.select(
        Configuration.id, Configuration.template_id, Configuration.provenance,
        Configuration.status, Configuration.created_at, Configuration.decided_at,
        Configuration.applied_at, is_current_release().label("current"),
        current_dhcp_source().label("source_is_current"),
        Academy.enabled.label("academy_enabled"),
    ).join(Academy, Academy.academy_id == Configuration.academy_id)).mappings()

    rows = []
    linked_template_ids = set()
    for config in configurations:
        snapshot = config["provenance"] or {}
        template_id = config["template_id"]
        template = templates.get(template_id)
        if template is not None:
            linked_template_ids.add(template_id)
        else:
            # A historical configuration can outlive its source template.
            # Show the source snapshot without inventing historical dates.
            template = {
                "id": snapshot.get("template_id", template_id),
                "template_type": snapshot.get("template_type", "—"),
                "version": snapshot.get("template_version", "—"),
                "created_at": None, "approved_at": None, "status": None,
            }
        closed_rejected = config["status"] == "rejected"
        closed_superseded = config["status"] == "pending" and not config["source_is_current"]
        milestones = 4 + int(config["status"] == "approved") + int(config["applied_at"] is not None)
        rows.append({
            "template": template, "configuration": dict(config),
            "reason": snapshot.get("template_change_reason", template.get("change_reason")),
            "academy_name": snapshot.get("academy_name"),
            "submitted_at": config["created_at"], "sort_id": config["id"],
            "progress": 100 if closed_rejected or closed_superseded else round(milestones * 100 / 6),
            "closed_rejected": closed_rejected,
            "closed_superseded": closed_superseded,
            "can_open_configuration": can_open_any_configuration or (
                is_technician and config["academy_enabled"] and config["current"]
            ),
        })

    for template_id, template in templates.items():
        if template_id not in linked_template_ids:
            closed_rejected = template["status"] == "rejected"
            progress = None
            if template["template_type"] == "dhcp":
                progress = 100 if closed_rejected else (33 if template["status"] == "approved" else 17)
            rows.append({
                "template": template, "configuration": None,
                "reason": template["change_reason"], "academy_name": None,
                "submitted_at": template["created_at"], "sort_id": template_id,
                "progress": progress,
                "closed_rejected": closed_rejected,
                "can_open_configuration": False,                
            })

    def sort_key(row):
        date = row["submitted_at"]
        if date.utcoffset() is None:
            date = date.replace(tzinfo=timezone.utc)
        return date, row["configuration"] is not None, row["sort_id"]

    rows.sort(key=sort_key, reverse=True)
    return render_template("read/configuration_status.html", rows=rows, display_utc=display_utc)