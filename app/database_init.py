from sqlalchemy import inspect

from database.dbconfig import db


def check_tables_exist():
    """
    Check whether the users table exists.
    """
    inspector = inspect(db.engine)

    return inspector.has_table("users")


def init_database(seed=False):
    """
    Initialise database tables.

    Parameters:
        seed (bool):
            If True, populate demonstration users
            after creating database tables.

    Must be called within Flask application context.
    """

    # Import models to register tables
    from database.models import User, Academy

    if not check_tables_exist():
        print("Creating database tables...")
    else:
        print("Database tables already exist.")

    # Creates any missing tables
    db.create_all()

    print("Database schema initialised.")

    if seed:
        print("Seeding demonstration users...")

        from app.seed import seed_users

        return seed_users()

    return None