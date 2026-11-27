# region app setup

# add required OS and system modules to work with directory paths
import sys
import os
import logging
import click

#Add project root to Python path (required to allow import from sibling directories in directory structure)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# Import required items to work with data and other app items
from flask import Flask, render_template, request, url_for
from flask_login import LoginManager, logout_user
from flask_wtf.csrf import CSRFProtect
from database.dbconfig import db, configure_database
from database.models import User

#Create an instance of the app
app = Flask(__name__)

# Initialise csrf
csrf = CSRFProtect(app)

#environment variable approach, defaults to string if not found
hosted = os.getenv('PORTAL_HOSTED', '').lower() == 'true' or os.getenv('RENDER') == 'true'
local_secret = 'Not-very-secret-key-change-in-production'
secret_key = os.environ.get('SECRET_KEY', local_secret)
if hosted:
    if secret_key == local_secret or len(secret_key.strip()) < 32:
        raise RuntimeError('Hosted mode requires a generated SECRET_KEY.')
    if not os.getenv('DATABASE_URL', '').startswith(
        ('postgresql://', 'postgres://', 'postgresql+psycopg2://')
    ):
        raise RuntimeError('Hosted mode requires a PostgreSQL DATABASE_URL.')

app.config['SECRET_KEY'] = secret_key
app.config['ALLOW_REGISTRATION'] = (
    not hosted and os.getenv('ALLOW_REGISTRATION', 'false').lower() == 'true'
)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = (
    hosted or os.getenv('SESSION_COOKIE_SECURE', 'false').lower() == 'true'
)


# Initialise database
# Must happen before dabatabse operations
configure_database(app)


# Initialise Flask-login
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'auth.login' #redirect here if not logged in
login_manager.login_message = 'Please log in to access this page'
login_manager.login_message_category = 'info'

@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (ValueError, TypeError):
        return None

@app.before_request
def end_disabled_user_session():
    from flask_login import current_user

    if getattr(current_user, "enabled", None) is False:
        logout_user()

# endregion app setup


# region app routes

#import routes after app creation to prevent circular imports
# Import Routes for application
from app.routes.generic_routes import generic_bp
app.register_blueprint(generic_bp)

# Register authentication routes
from app.routes.auth_routes import auth_bp
app.register_blueprint(auth_bp, url_prefix="/auth")

from app.routes.academy_routes import academy_bp
app.register_blueprint(academy_bp, url_prefix="/academies")

from app.routes.template_routes import template_bp
app.register_blueprint(template_bp, url_prefix="/template-versions")

from app.routes.user_routes import user_bp
app.register_blueprint(user_bp, url_prefix="/users")

# endregion app routes


# Display actions only if user is eligible
# If user is not eligible then will not run this block
@app.context_processor
def inject_review_navigation():
    from flask_login import current_user
    from app.routes.template_routes import (
        eligible_configuration_reviews, eligible_dhcp_reviews, outstanding_technician_work,
    )

    return {
        "nav_dhcp_reviews": eligible_dhcp_reviews(current_user),
        "nav_configuration_reviews": eligible_configuration_reviews(current_user),
        "nav_technician_work": outstanding_technician_work(current_user),
    }
# end import if user is eligible


# region database commands
@app.cli.command("init-db")
def init_db_command():
    """Create any missing database tables."""
    from app.database_init import init_database
    init_database(seed=False)
    click.echo("Database initialisation complete.")


@app.cli.command("seed-db")
def seed_db_command():
    """Populate demonstration users."""
    if hosted:
        raise click.ClickException('Demonstration seeding is disabled in hosted mode.')
    from app.database_init import init_database
    try:
        result = init_database(seed=True)
    except ValueError as error:
        raise click.ClickException(str(error)) from error
    click.echo(
        f"Seeding complete: "
        f"{result['created']} created, "
        f"{result['skipped']} skipped."
    )


@app.cli.command('bootstrap-admin')
def bootstrap_admin_command():
    """Create the first administrator in an empty hosted user table."""
    from email_validator import EmailNotValidError, validate_email
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    if not hosted:
        raise click.ClickException('This bootstrap command is for hosted PostgreSQL only.')

    try:
        db.session.execute(text('LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE'))
        active_admin = db.session.scalar(db.select(User.id).where(
            User.role == 'admin', User.enabled.is_(True),
        ).limit(1))
        if active_admin is not None:
            click.echo('An enabled admin already exists.')
            return
        if db.session.scalar(db.select(User.id).limit(1)) is not None:
            raise click.ClickException('User table is not empty; bootstrap refused.')

        email = os.getenv('BOOTSTRAP_ADMIN_EMAIL', '').strip().lower()
        password = os.getenv('BOOTSTRAP_ADMIN_PASSWORD', '')
        try:
            email = validate_email(email, check_deliverability=False, test_environment=True).normalized
        except EmailNotValidError:
            raise click.ClickException('Provide a valid bootstrap email.') from None
        if len(email) > 255 or not 12 <= len(password) <= 128:
            raise click.ClickException('Check the bootstrap email length and use a 12–128 character password.')

        account = User(email=email, role='admin', enabled=True)
        account.set_password(password)
        db.session.add(account)
        db.session.commit()
        click.echo('Initial admin created.')
    except SQLAlchemyError:
        raise click.ClickException('Bootstrap failed. Check the hosted database and schema.') from None
    finally:
        db.session.rollback()


# endregion database commands


#added for Gunicorn to run (on Render hosting) - includes database seeding if required
application = app

# region main app runner
if __name__ =='__main__':
    app.run(debug=True)

# endregion main app runner
