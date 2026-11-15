import re

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError, OperationalError

from app.routes.decorators import admin_required
from database.dbconfig import db
from database.models import TemplateVersion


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
        if not body.strip():
            flash("Enter template content.", "danger")
            return render_template("create/create_template_version.html"), 400

        # Capture the identity before any rollback. One request owns this transaction.
        creator_id = int(current_user.get_id())
        for _ in range(3):
            try:
                latest = db.session.scalar(
                    db.select(db.func.max(TemplateVersion.version)).where(
                        TemplateVersion.template_type == template_type
                    )
                )
                draft = TemplateVersion(
                    template_type=template_type,
                    version=(latest or 0) + 1,
                    body=body,
                    creator_id=creator_id,
                    status="draft",
                )
                db.session.add(draft)
                db.session.commit()
                flash("Template draft created for peer review.", "success")
                return redirect(url_for("template_versions.list_templates"))
            except IntegrityError as error:
                db.session.rollback()
                if not is_version_conflict(error):
                    raise
            except OperationalError:
                db.session.rollback()
                current_app.logger.exception("Template creation database operation failed")
                flash("Unable to create the draft. Please try again.", "danger")
                return render_template("create/create_template_version.html"), 503

        flash("Another draft was created at the same time. Please try again.", "danger")
        return render_template("create/create_template_version.html"), 503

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