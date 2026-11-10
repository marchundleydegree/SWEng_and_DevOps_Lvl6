import os

from database.dbconfig import db
from database.models import User


def seed_users():
    """
    Create 10 demonstration users.

    Roles:
        2 administrators
        4 engineers
        4 technicians

    Existing users are skipped to prevent duplicates.
    Password is obtained from SEED_USER_PASSWORD.
    """

    password = os.getenv("SEED_USER_PASSWORD")

    if not password:
        raise ValueError(
            "SEED_USER_PASSWORD is not defined. "
            "Set it in your .env file before seeding."
        )

    if len(password) < 12:
        raise ValueError(
            "SEED_USER_PASSWORD must be at least "
            "12 characters long."
        )

    # Demonstration users
    users = [
        # Administrators
        {
            "email": "admin.arena@example.test",
            "role": "admin"
        },
        {
            "email": "admin.coulsdon@example.test",
            "role": "admin"
        },

        # Engineers
        {
            "email": "engineer.hadley@example.test",
            "role": "engineer"
        },
        {
            "email": "engineer.lister@example.test",
            "role": "engineer"
        },
        {
            "email": "engineer.longmeadow@example.test",
            "role": "engineer"
        },
        {
            "email": "engineer.park@example.test",
            "role": "engineer"
        },

        # Technicians
        {
            "email": "technician.arena@example.test",
            "role": "technician"
        },
        {
            "email": "technician.coulsdon@example.test",
            "role": "technician"
        },
        {
            "email": "technician.hadley@example.test",
            "role": "technician"
        },
        {
            "email": "technician.lister@example.test",
            "role": "technician"
        },
    ]

    created = 0
    skipped = 0

    try:
        for user_data in users:

            email = user_data["email"].lower()

            # Check if user already exists
            existing_user = db.session.scalar(
                db.select(User).filter_by(email=email)
            )

            if existing_user:
                skipped += 1
                print(f"Skipped existing user: {email}")
                continue

            # Create user
            user = User(
                email=email,
                role=user_data["role"],
                enabled=True
            )

            # Hash password before storing
            user.set_password(password)

            db.session.add(user)
            created += 1

        # Commit all new users
        db.session.commit()

    except Exception:
        db.session.rollback()
        raise

    print("\nUser seeding complete")
    print(f"Created: {created}")
    print(f"Skipped: {skipped}")

    return {
        "created": created,
        "skipped": skipped
    }