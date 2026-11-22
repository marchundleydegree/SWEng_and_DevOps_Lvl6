import re

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import aliased

from app.routes.decorators import admin_required
from database.dbconfig import db
from database.models import User


user_bp = Blueprint("users", __name__)
ACCOUNT_ROLES = ("admin", "engineer", "technician")
EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@.]+")


@user_bp.route("/")
@login_required
@admin_required
def list_users():
    users = db.session.scalars(db.select(User).order_by(User.email)).all()
    return render_template("read/read_users.html", users=users)


@user_bp.route("/create", methods=["GET", "POST"])
@login_required
@admin_required
def create_user():
    email = ""
    role = ""

    def show_form(status=200):
        return render_template("create/create_user.html", email=email, role=role,
                               roles=ACCOUNT_ROLES), status

    if request.method == "GET":
        return show_form()

    email = request.form.get("email", "").strip().lower()
    role = request.form.get("role", "")
    password = request.form.get("password", "")
    confirmation = request.form.get("confirm_password", "")

    if len(email) > 255 or not EMAIL_PATTERN.fullmatch(email):
        flash("Enter a valid email address.", "danger")
    elif role not in ACCOUNT_ROLES:
        flash("Choose one of the listed account roles.", "danger")
    elif not 12 <= len(password) <= 128:
        flash("Use a password between 12 and 128 characters.", "danger")
    elif password != confirmation:
        flash("Passwords do not match.", "danger")
    else:
        account = User(email=email, role=role, enabled=True)
        account.set_password(password)
        try:
            db.session.add(account)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Could not create the account. Check that the email is not already in use.", "danger")
            return show_form(409)
        except OperationalError:
            db.session.rollback()
            current_app.logger.warning("Database unavailable during account creation")
            flash("Could not save the account. Please retry.", "danger")
            return show_form(503)

        flash("Account created.", "success")
        return redirect(url_for("users.list_users"), code=303)

    return show_form(400)


@user_bp.route("/<int:user_id>/disable", methods=["GET", "POST"])
@login_required
@admin_required
def disable_user(user_id):
    actor_id = current_user.id
    if user_id == actor_id:
        abort(403, description="You cannot disable your own account.")

    target = db.get_or_404(User, user_id)
    if not target.enabled:
        abort(409, description="This account is already disabled.")
    if request.method == "GET":
        return render_template("update/confirm_disable_user.html", target=target)
    if request.form.get("confirm_disable") != "yes":
        abort(400, description="Confirm that you want to disable this account.")

    actor = aliased(User)
    enabled_admin_exists = db.select(actor.id).where(
        actor.id == actor_id, actor.role == "admin", actor.enabled.is_(True),
    ).exists()
    try:
        result = db.session.execute(db.update(User).where(
            User.id == user_id,
            User.id != actor_id,
            User.enabled.is_(True),
            enabled_admin_exists,
        ).values(enabled=False).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            db.session.rollback()
            abort(409, description="The account state changed. Reload the user list.")
        db.session.commit()
    except OperationalError:
        db.session.rollback()
        current_app.logger.warning("Database unavailable during account disabling")
        abort(503, description="Could not disable the account. Reload the user list and retry.")

    flash("Account disabled. Existing history was retained.", "success")
    return redirect(url_for("users.list_users"), code=303)