import os
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def configure_database(app):
    # Use PostgreSQL if DATABASE_URL is defined,
    # otherwise default to local SQLite.
    database_url = os.getenv("DATABASE_URL")

    #The following block resolves the mismatch between local psycopg2 and the Render hosted psycopg3 versions
    if not database_url:
        database_url = "sqlite:///app.db"
    elif database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+psycopg2://", 1)
    elif database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg2://", 1)

    app.config["SQLALCHEMY_DATABASE_URI"] = database_url
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # Initialise SQLAlchemy after configuration
    db.init_app(app)