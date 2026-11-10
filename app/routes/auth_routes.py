import os
from urllib.parse import urlsplit
from flask import Blueprint,render_template,redirect,url_for,request,flash,current_app
from flask_login import login_user,logout_user,login_required,current_user
from sqlalchemy.exc import IntegrityError
from database.dbconfig import db
from database.models import User


# Define Blueprint
auth_bp = Blueprint('auth', __name__)


# region login

@auth_bp.route('/login', methods=['GET', 'POST'], strict_slashes=False)
def login():

    # If already authenticated, redirect to homepage
    if current_user.is_authenticated:
        return redirect(url_for('generic.show_mainpage'))

    # Process submitted login details
    if request.method == 'POST':

        lookup_email = request.form.get('email', '').strip().lower()
        lookup_password = request.form.get('password', '')

        # Retrieve user using email address
        user = db.session.scalar(
            db.select(User).filter_by(email=lookup_email)
        )

        # Check user exists, is enabled, and password is correct
        if (
            user is not None
            and user.is_active
            and user.check_password(lookup_password)
        ):
            # Establish authenticated session
            login_user(user)
            current_app.logger.info(
                f'User logged in: {lookup_email}'
            )

            # Redirect to originally requested page if safe
            next_page = request.args.get('next')
            if next_page:
                parsed_url = urlsplit(next_page)
                # Allow only local relative URLs
                if (
                    not parsed_url.scheme
                    and not parsed_url.netloc
                    and next_page.startswith('/')
                    and not next_page.startswith('//')
                    and not next_page.startswith('/\\')
                ):
                    return redirect(next_page)

            # Otherwise return to homepage
            return redirect(url_for('generic.show_mainpage'))
        else:
            current_app.logger.warning(
                f'Login failed: invalid credentials for {lookup_email}'
            )
            flash(
                'Login unsuccessful. Please check your email and password.',
                'danger'
            )

    # GET request - display login page
    return render_template('auth/login.html')

# endregion login


# region logout

@auth_bp.route('/logout', methods=['POST'], strict_slashes=False)
@login_required
def logout():
    user_email = current_user.email
    # Terminate authenticated session
    logout_user()
    current_app.logger.info(
        f'User logged out: {user_email}'
    )
    flash('You have been logged out.', 'success')
    return redirect(url_for('auth.login'))

# endregion logout


# region registration

@auth_bp.route('/register', methods=['GET', 'POST'], strict_slashes=False)
def register():
    # Public registration disabled unless explicitly enabled
    if not current_app.config.get('ALLOW_REGISTRATION', False):
        current_app.logger.warning(
            'Registration attempted while disabled'
        )
        return 'Registration is currently disabled.', 403

    # Already authenticated users do not need to register
    if current_user.is_authenticated:
        return redirect(url_for('generic.show_mainpage'))

    # Process submitted registration
    if request.method == 'POST':
        desired_email = request.form.get(
            'email', ''
        ).strip().lower()
        desired_password = request.form.get(
            'password', ''
        )
        confirm_password = request.form.get(
            'confirm_password', ''
        )
        # Validate submitted information
        if not desired_email or not desired_password:
            flash('Email and password are required.', 'danger')
            return render_template('auth/register.html')
        if (
            len(desired_email) > 255
            or '@' not in desired_email
        ):
            flash('Please enter a valid email address.', 'danger')
            return render_template('auth/register.html')
        if len(desired_password) < 12:
            flash(
                'Password must contain at least 12 characters.',
                'danger'
            )
            return render_template('auth/register.html')
        if desired_password != confirm_password:
            flash('Passwords do not match.', 'danger')
            return render_template('auth/register.html')
        # Check whether email is already registered
        existing_user = db.session.scalar(
            db.select(User).filter_by(email=desired_email)
        )
        if existing_user:
            current_app.logger.warning(
                f'Registration failed: email already exists: {desired_email}'
            )
            flash(
                'This email address is not available for use.',
                'danger'
            )
            return render_template('auth/register.html')
        try:
            # Create new account with lowest available role
            new_user = User(
                email=desired_email,
                role='technician',
                enabled=True
            )
            # Hash password using Werkzeug model method
            new_user.set_password(desired_password)
            # Commit user to database
            db.session.add(new_user)
            db.session.commit()
            current_app.logger.info(
                f'User registered: {desired_email}'
            )
            flash(
                'Account created! You can now log in.',
                'success'
            )
            return redirect(url_for('auth.login'))

        except IntegrityError:
            db.session.rollback()
            current_app.logger.warning(
                'Registration failed: duplicate or invalid account'
            )
            flash(
                'Unable to create an account with these details.',
                'danger'
            )
            return render_template('auth/register.html'), 400

        except Exception:
            db.session.rollback()
            current_app.logger.exception(
                'Unexpected error during user registration'
            )
            flash(
                'Account creation failed. Please try again.',
                'danger'
            )
            return render_template('auth/register.html'), 500

    # GET request - display registration page
    return render_template('auth/register.html')

# endregion registration