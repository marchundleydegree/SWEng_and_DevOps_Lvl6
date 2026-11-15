import pytest
from sqlalchemy.exc import IntegrityError


def test_different_types_can_have_the_same_version(client, app):
    from database.dbconfig import db
    from database.models import TemplateVersion, User

    with app.app_context():
        admin = db.session.scalar(db.select(User).filter_by(email="admin@example.test"))
        db.session.add_all([
            TemplateVersion(template_type="dhcp", version=1, body="Example A", creator_id=admin.id),
            TemplateVersion(template_type="dns", version=1, body="Example B", creator_id=admin.id),
        ])
        db.session.commit()
        records = db.session.scalars(db.select(TemplateVersion)).all()
        assert {(item.template_type, item.version) for item in records} == {
            ("dhcp", 1), ("dns", 1)
        }


def test_duplicate_version_within_type_is_rejected(client, app):
    from database.dbconfig import db
    from database.models import TemplateVersion, User

    with app.app_context():
        admin = db.session.scalar(db.select(User).filter_by(email="admin@example.test"))
        db.session.add(TemplateVersion(
            template_type="dhcp", version=1, body="First", creator_id=admin.id
        ))
        db.session.commit()
        db.session.add(TemplateVersion(
            template_type="dhcp", version=1, body="Duplicate", creator_id=admin.id
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert db.session.scalar(
            db.select(db.func.count()).select_from(TemplateVersion)
        ) == 1


@pytest.mark.parametrize(
    ("template_type", "version", "body"),
    [("dhcp", 0, "Example"), ("DHCP", 1, "Example"), ("", 1, "Example"), ("dns", 1, "")],
)
def test_database_rejects_invalid_version_records(client, app, template_type, version, body):
    from database.dbconfig import db
    from database.models import TemplateVersion, User

    with app.app_context():
        admin = db.session.scalar(db.select(User).filter_by(email="admin@example.test"))
        db.session.add(TemplateVersion(
            template_type=template_type, version=version, body=body, creator_id=admin.id
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert db.session.scalar(
            db.select(db.func.count()).select_from(TemplateVersion)
        ) == 0


def test_new_template_version_defaults_to_draft(client, app):
    from database.dbconfig import db
    from database.models import TemplateVersion, User

    with app.app_context():
        creator = db.session.scalar(db.select(User).filter_by(email="admin@example.test"))
        draft = TemplateVersion(
            template_type="dhcp", version=1, body="Fictional example", creator_id=creator.id
        )
        db.session.add(draft)
        db.session.commit()
        db.session.refresh(draft)
        assert draft.status == "draft"
        assert draft.reviewer_id is None
        assert draft.approved_at is None


def test_approved_template_records_a_different_reviewer(client, app):
    from datetime import datetime, timezone
    from database.dbconfig import db
    from database.models import TemplateVersion, User

    with app.app_context():
        creator = db.session.scalar(db.select(User).filter_by(email="admin@example.test"))
        reviewer = db.session.scalar(db.select(User).filter_by(email="engineer@example.test"))
        template = TemplateVersion(
            template_type="dhcp", version=1, body="Fictional example",
            creator_id=creator.id, status="approved", reviewer_id=reviewer.id,
            approved_at=datetime.now(timezone.utc),
        )
        db.session.add(template)
        db.session.commit()
        db.session.refresh(template)
        assert template.status == "approved"
        assert template.reviewer_id == reviewer.id
        assert template.approved_at is not None


@pytest.mark.parametrize("invalid_case", ["self_review", "missing_reviewer", "missing_time", "draft_with_reviewer", "unknown_status"])
def test_invalid_template_approval_details_are_rejected(client, app, invalid_case):
    from datetime import datetime, timezone
    from database.dbconfig import db
    from database.models import TemplateVersion, User

    with app.app_context():
        creator = db.session.scalar(db.select(User).filter_by(email="admin@example.test"))
        reviewer = db.session.scalar(db.select(User).filter_by(email="engineer@example.test"))
        fields = {
            "status": "approved",
            "reviewer_id": reviewer.id,
            "approved_at": datetime.now(timezone.utc),
        }
        if invalid_case == "self_review":
            fields["reviewer_id"] = creator.id
        elif invalid_case == "missing_reviewer":
            fields["reviewer_id"] = None
        elif invalid_case == "missing_time":
            fields["approved_at"] = None
        elif invalid_case == "draft_with_reviewer":
            fields["status"] = "draft"
        else:
            fields["status"] = "unknown"

        db.session.add(TemplateVersion(
            template_type="dhcp", version=1, body="Fictional example",
            creator_id=creator.id, **fields,
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert db.session.scalar(
            db.select(db.func.count()).select_from(TemplateVersion)
        ) == 0