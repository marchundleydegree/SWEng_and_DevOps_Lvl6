from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import login_required

from app.routes.decorators import admin_required
from database.dbconfig import db
from database.models import Academy
from sqlalchemy.exc import IntegrityError


academy_bp = Blueprint("academy", __name__)

@academy_bp.route("/")
@login_required
@admin_required
def list_academies():
    academies = db.session.scalars(
        db.select(Academy).order_by(Academy.academy_name)
    ).all()

    return render_template(
        "read/read_academies.html",
        academies=academies
    )

@academy_bp.route("/create", methods=["GET", "POST"])
@login_required
@admin_required
def create_academies():
    if request.method == "POST":
        academy_name = request.form.get("academy_name", "").strip()
        octet_text = request.form.get("second_octet", "").strip()

        #Validate the academy name
        if not academy_name:
            flash("Enter an academy name.", "danger")
            return render_template("create/create_academies.html"), 400

        if len(academy_name) > 255:
            flash("Academy name must be less than 255 characters", "danger")
            return render_template("create/create_academies.html"), 400

        #Validate the identifier is a whole number with an accurate range
        try:
            second_octet = int(octet_text)
        except ValueError:
            flash("Enter a whole number from 1 to 254", "danger")
            return render_template("create/create_academies.html"), 400

        if not 1 <= second_octet <= 254:
            flash("Enter a whole number from 1 to 254", "danger")
            return render_template("create/create_academies.html"), 400

        #Include disabled academies as their identifiers remain reserved
        existing_academy = db.session.scalar(
            db.select(Academy).filter_by(second_octet=second_octet)
        )

        if existing_academy is not None:
            flash("This Site identifier has already been assigned "
                  "and cannot be re-used", "danger"
                  )
            return render_template("create/create_academies.html"), 400

        academy = Academy(
            academy_name=academy_name,
            second_octet=second_octet
        )

        try:
            db.session.add(academy)
            db.session.commit()
        except IntegrityError:
            #The database constraints will be the final check if concurrent requests use the same identifier
            db.session.rollback()
            flash("Unable to save the academy. Check the details and try again (is the identifier already in use?)", "danger")
            return render_template("create/create_academies.html"), 400

        flash("Academy created sucessfully", "success")
        return redirect(url_for("academy.list_academies"))

    return render_template("create/create_academies.html")

@academy_bp.route("/<int:id>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def edit_academies(id):
    academy = db.get_or_404(Academy, id)

    if request.method == "POST":
        #The identifier is permanent and must not be submitted for editing
        if "second_octet" in request.form:
            flash("A site identifier cannot be changed after creation", "danger")
            return render_template("update/update_academies.html", academy=academy), 400

        academy_name = request.form.get("academy_name", "").strip()

        if not academy_name:
            flash("Enter an academy name", "danger")
            return render_template("update/update_academies.html", academy=academy), 400

        if len(academy_name) > 255:
            flash("Academy name must be less than 255 characters", "danger")
            return render_template("update/update_academies.html", academy=academy), 400

        academy.academy_name = academy_name
        db.session.commit()

        flash("Academy updated sucessfully", "success")
        return redirect(url_for("academy.list_academies"))

                
    return render_template("update/update_academies.html", academy=academy)


@academy_bp.route("/<int:id>")
@login_required
@admin_required
def academy_detail(id):
    academy = db.get_or_404(Academy, id)

    return render_template("read/academy_detail.html", academy=academy)

@academy_bp.route("/<int:id>/deactivate", methods=["GET", "POST"])
@login_required
@admin_required
def deactivate_academy(id):
    academy = db.get_or_404(Academy, id)

    if request.method == "POST":
        if academy.enabled:
            academy.enabled = False
            db.session.commit()
            flash("Academy deactivated.", "success")
        else:
            flash("Academy is already deactivated.", "info")
        return redirect(url_for("academy.academy_detail", id=academy.academy_id))

    return render_template("update/confirm_deactivate_academy.html", academy=academy)


@academy_bp.route("/<int:id>/reactivate", methods=["POST"])
@login_required
@admin_required
def reactivate_academy(id):
    academy = db.get_or_404(Academy, id)

    if not academy.enabled:
        academy.enabled = True
        db.session.commit()
        flash("Academy reactivated.", "success")
    else:
        flash("Academy is already active.", "info")
    return redirect(url_for("academy.academy_detail", id=academy.academy_id))