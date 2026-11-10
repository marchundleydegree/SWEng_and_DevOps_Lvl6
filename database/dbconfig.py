import os
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def configure_database(app):
    # Use PostgreSQL if DATABASE_URL is defined,
    # otherwise default to local SQLite.
    database_url = os.getenv("DATABASE_URL")

    if database_url:
        # Support older PostgreSQL connection strings
        if database_url.startswith("postgres://"):
            database_url = database_url.replace(
                "postgres://", "postgresql://", 1
            )
    else:
        database_url = "sqlite:///app.db"

    app.config["SQLALCHEMY_DATABASE_URI"] = database_url
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # Initialise SQLAlchemy after configuration
    db.init_app(app)