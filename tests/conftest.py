import re
import sys
import os
from sqlalchemy import inspect, text
import pytest


TEST_PASSWORD = "fictional-test-password-123"


@pytest.fixture(scope="session")
def app():
    # Database selection must precede the module-level app import.
    if "app" in sys.modules:
        pytest.fail(
            "The application was imported before the test database was configured. "
            "Use a shared app fixture or app factory before combining test suites."
        )

    backend = os.environ.get("TEST_DATABASE_BACKEND", "sqlite")
    if backend not in ("sqlite", "postgres"):
        pytest.fail("TEST_DATABASE_BACKEND must be sqlite or postgres")

    # Fixed test-only destination: never read a development or live DATABASE_URL.
    postgres_url = (
        "postgresql+psycopg2://portal_test:portal_test_password@"
        "127.0.0.1:55432/portal_disposable_test"
    )

    with pytest.MonkeyPatch.context() as env:
        env.setenv("DATABASE_URL", "sqlite://" if backend == "sqlite" else postgres_url)
        env.setenv("SECRET_KEY", "sprint-1-test-key-not-for-production")
        env.setenv("ALLOW_REGISTRATION", "false")
        env.setenv("SESSION_COOKIE_SECURE", "false")

        from app import app as application
        from database.dbconfig import db

        application.config.update(TESTING=True, WTF_CSRF_ENABLED=True)

        with application.app_context():
            url = db.engine.url
            if backend == "sqlite":
                if url.drivername != "sqlite" or url.database not in (None, "", ":memory:"):
                    pytest.fail("Refusing to run: database is not in-memory SQLite")
                print("Test database: in-memory SQLite")
            else:
                if (
                    url.drivername != "postgresql+psycopg2"
                    or url.host != "127.0.0.1"
                    or url.port != 55432
                    or url.database != "portal_disposable_test"
                    or url.username != "portal_test"
                    or url.query
                ):
                    pytest.fail("Refusing to run: unexpected PostgreSQL test destination")
                with db.engine.connect() as connection:
                    database, role = connection.execute(
                        text("SELECT current_database(), current_user")
                    ).one()
                    if (database, role) != ("portal_disposable_test", "portal_test"):
                        pytest.fail("Refusing to run: unexpected connected database or role")
                    if inspect(connection).get_table_names(schema="public"):
                        pytest.fail("Refusing to run: disposable test schema is not empty")
                print("Test database: disposable PostgreSQL / portal_disposable_test")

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