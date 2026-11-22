from datetime import datetime, timezone
from sqlalchemy import DDL, event

from flask_login import UserMixin
from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from database.dbconfig import db

# Define SQL expressions for use with templates
TEMPLATE_STATUS_CHECK = "status IN ('draft', 'approved', 'rejected')"
TEMPLATE_DECISION_CHECK = (
    "(status = 'draft' AND reviewer_id IS NULL AND approved_at IS NULL "
    "AND rejected_at IS NULL AND rejection_reason IS NULL) OR "
    "(status = 'approved' AND reviewer_id IS NOT NULL AND reviewer_id <> creator_id "
    "AND approved_at IS NOT NULL AND rejected_at IS NULL AND rejection_reason IS NULL) OR "
    "(status = 'rejected' AND reviewer_id IS NOT NULL AND reviewer_id <> creator_id "
    "AND approved_at IS NULL AND rejected_at IS NOT NULL AND rejection_reason IS NOT NULL "
    "AND length(trim(rejection_reason)) BETWEEN 1 AND 500)"
)
# End defining SQL Expressions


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


class TemplateVersion(db.Model):
    __tablename__ = "template_versions"

    id = db.Column(db.Integer, primary_key=True)
    # Internal lowercase type key, for example "dhcp", "hyper-v", or "dns".
    template_type = db.Column(db.String(64), nullable=False)
    version = db.Column(db.Integer, nullable=False)
    body = db.Column(db.Text, nullable=False)
    change_reason = db.Column(db.String(240), nullable=True)
    creator_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="draft")
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    approved_at = db.Column(db.DateTime(timezone=True), nullable=True)
    rejected_at = db.Column(db.DateTime(timezone=True), nullable=True)
    rejection_reason = db.Column(db.String(500), nullable=True)
    corrects_template_id = db.Column(
        db.Integer,
        db.ForeignKey("template_versions.id", name="fk_template_corrects_template", ondelete="RESTRICT"),
        nullable=True,
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        db.UniqueConstraint("template_type", "version", name="uq_template_type_version"),
        db.CheckConstraint("version >= 1", name="check_template_version_positive"),
        db.CheckConstraint(
            "length(template_type) BETWEEN 1 AND 64 AND template_type = lower(template_type)",
            name="check_template_type_key",
        ),
        db.CheckConstraint("length(body) > 0", name="check_template_body_not_empty"),
        db.CheckConstraint(TEMPLATE_STATUS_CHECK, name="check_template_status"),
        db.CheckConstraint(TEMPLATE_DECISION_CHECK, name="check_template_approval_details"),        
    )


class Configuration(db.Model):
    __tablename__ = "configurations"

    id = db.Column(db.Integer, primary_key=True)
    academy_id = db.Column(db.Integer, db.ForeignKey("academies.academy_id"), nullable=False)
    template_id = db.Column(db.Integer, db.ForeignKey("template_versions.id"), nullable=False)
    submitter_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False,
                           default=lambda: datetime.now(timezone.utc))
    provenance = db.Column(db.JSON, nullable=False)
    output_text = db.Column(db.Text, nullable=False)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id", name="fk_configurations_reviewer"))
    decided_at = db.Column(db.DateTime(timezone=True))
    rejection_reason = db.Column(db.String(240))
    applied_by_id = db.Column(db.Integer, db.ForeignKey("users.id", name="fk_configurations_applier"))
    applied_at = db.Column(db.DateTime(timezone=True))

    __table_args__ = (
        db.CheckConstraint("length(output_text) > 0", name="check_configuration_output_not_empty"),
        db.CheckConstraint(
            "(status = 'pending' AND reviewer_id IS NULL AND decided_at IS NULL "
            "AND rejection_reason IS NULL) OR "
            "(status IN ('approved', 'rejected') AND reviewer_id IS NOT NULL "
            "AND reviewer_id <> submitter_id AND decided_at IS NOT NULL AND "
            "((status = 'approved' AND rejection_reason IS NULL) OR "
            "(status = 'rejected' AND rejection_reason IS NOT NULL "
            "AND length(trim(rejection_reason)) BETWEEN 1 AND 240)))",
            name="check_configuration_decision",
        ),
        db.CheckConstraint(
            "(applied_by_id IS NULL AND applied_at IS NULL) OR "
            "(status = 'approved' AND applied_by_id IS NOT NULL AND applied_at IS NOT NULL)",
            name="check_configuration_application",
        ),
    )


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