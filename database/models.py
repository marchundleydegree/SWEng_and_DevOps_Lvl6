from datetime import datetime, timezone
from sqlalchemy import DDL, event

from flask_login import UserMixin
from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from database.dbconfig import db


class User(UserMixin, db.Model):

    __tablename__ = "users"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    email = db.Column(
        db.String(255),
        unique=True,
        nullable=False,
        index=True
    )

    password_hash = db.Column(
        db.String(255),
        nullable=False
    )

    role = db.Column(
        db.String(20),
        nullable=False,
        default="technician"
    )

    enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    # Database constraints
    __table_args__ = (
        db.CheckConstraint(
            "role IN ('admin', 'engineer', 'technician')",
            name="check_user_role"
        ),
    )

    # Flask-Login integration
    def get_id(self):
        return str(self.id)

    @property
    def is_admin(self):
        return self.role == "admin"

    @property
    def is_active(self):
        return self.enabled

    # Password management
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(
            self.password_hash,
            password
        )

    def __repr__(self):
        return f"<User {self.email}>"


class Academy(db.Model):
    __tablename__ = "academies"

    academy_id = db.Column(
        db.Integer,
        primary_key=True
    )

    academy_name = db.Column(
    db.String(255),
        nullable=False
    )

    second_octet = db.Column(
        db.Integer,
        unique=True,
        nullable=False
    )

    enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )

    __table_args__ = (
        db.CheckConstraint(
            "second_octet >= 1 AND second_octet <=254",
            name="check_academy_second_octet_range"
        ),
    )

    def __repr__(self):
        return f"<Academy {self.academy_name}>"

event.listen(
    Academy.__table__,
    "after_create",
    DDL("""
        CREATE TRIGGER academy_identifier_immutable
        BEFORE UPDATE OF second_octet ON academies
        FOR EACH ROW
        WHEN OLD.second_octet IS NOT NEW.second_octet
        BEGIN
            SELECT RAISE(ABORT, 'academy identifier is immutable');
        END
    """).execute_if(dialect="sqlite"),
)

event.listen(
    Academy.__table__,
    "after_create",
    DDL("""
        CREATE OR REPLACE FUNCTION public.portal_test_guard_academy_identifier()
        RETURNS trigger AS $$
        BEGIN
            IF OLD.second_octet IS DISTINCT FROM NEW.second_octet THEN
                RAISE EXCEPTION 'academy identifier is immutable'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """).execute_if(dialect="postgresql"),
)

event.listen(
    Academy.__table__,
    "after_create",
    DDL("""
        CREATE TRIGGER academy_identifier_immutable
        BEFORE UPDATE OF second_octet ON academies
        FOR EACH ROW
        EXECUTE FUNCTION public.portal_test_guard_academy_identifier()
    """).execute_if(dialect="postgresql"),
)