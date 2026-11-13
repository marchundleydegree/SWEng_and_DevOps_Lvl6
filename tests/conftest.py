import re
import sys

import pytest


TEST_PASSWORD = "fictional-test-password-123"


@pytest.fixture(scope="session")
def app():
    # The current application configures its database at import time.
    # Refuse to reuse a previously imported app with an unknown database.
    if "app" in sys.modules:
        pytest.fail(
            "The application was imported before the test database was configured. "
            "Use a shared app fixture or app factory before combining test suites."
        )

    with pytest.MonkeyPatch.context() as env:
        env.setenv("DATABASE_URL", "sqlite://")
        env.setenv("SECRET_KEY", "sprint-1-test-key-not-for-production")
        env.setenv("ALLOW_REGISTRATION", "false")
        env.setenv("SESSION_COOKIE_SECURE", "false")

        from app import app as application
        from database.dbconfig import db

        application.config.update(
            TESTING=True,
            WTF_CSRF_ENABLED=True,
        )

        # Never run create_all/drop_all against a non-test database.
        with application.app_context():
            url = db.engine.url
            if url.drivername != "sqlite" or url.database not in (None, "", ":memory:"):
                pytest.fail("Refusing to run: database is not in-memory SQLite")

        yield application


@pytest.fixture
def client(app):
    from database.dbconfig import db
    from database.models import User

    with app.app_context():
        db.create_all()
        for role, enabled in (
            ("admin", True),
            ("engineer", True),
            ("technician", True),
            ("disabled", False),
        ):
            user = User(
                email=f"{role}@example.test",
                role="technician" if role == "disabled" else role,
                enabled=enabled,
            )
            user.set_password(TEST_PASSWORD)
            db.session.add(user)
        db.session.commit()

    with app.test_client() as test_client:
        yield test_client

    with app.app_context():
        db.session.remove()
        db.drop_all()


def csrf_token(client, path):
    response = client.get(path)
    assert response.status_code == 200
    match = re.search(
        r'name="csrf_token"\s+value="([^"]+)"',
        response.get_data(as_text=True),
    )
    assert match, f"No CSRF token found on {path}"
    return match.group(1)


def login(client, role="admin", password=TEST_PASSWORD):
    token = csrf_token(client, "/auth/login")
    return client.post(
        "/auth/login",
        data={
            "email": f"{role}@example.test",
            "password": password,
            "csrf_token": token,
        },
        follow_redirects=False,
    )


def create_academy(client, name="Test Academy", octet="10"):
    token = csrf_token(client, "/academies/create")
    return client.post(
        "/academies/create",
        data={"academy_name": name, "second_octet": octet, "csrf_token": token},
        follow_redirects=False,
    )


def academy_record(app, octet):
    from database.dbconfig import db
    from database.models import Academy

    with app.app_context():
        academy = db.session.scalar(
            db.select(Academy).filter_by(second_octet=octet)
        )
        if academy is None:
            return None
        return {
            "id": academy.academy_id,
            "name": academy.academy_name,
            "octet": academy.second_octet,
            "enabled": academy.enabled,
        }