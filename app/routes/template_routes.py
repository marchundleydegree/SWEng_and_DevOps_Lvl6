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