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