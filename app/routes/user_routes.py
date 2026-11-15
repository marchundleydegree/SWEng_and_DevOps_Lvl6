from flask import Blueprint, render_template
from flask_login import login_required

from app.routes.decorators import admin_required
from database.dbconfig import db
from database.models import User


user_bp = Blueprint("users", __name__)


@user_bp.route("/")
@login_required
@admin_required
def list_users():
    users = db.session.scalars(db.select(User).order_by(User.email)).all()
    return render_template("read/read_users.html", users=users)