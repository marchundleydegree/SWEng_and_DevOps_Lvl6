from flask import Blueprint, jsonify, render_template, request, redirect, url_for
from app.routes.decorators import current_user
from flask_login import login_required, current_user


# Create a blueprint
generic_bp = Blueprint('generic', __name__)


@generic_bp.route('/', strict_slashes=False)
def show_mainpage():
    #Unauthenticated users see the index page
    if current_user.is_anonymous:
        return render_template('index.html')
    #Authenticated users see the home page
    return render_template('generic/home.html')

@generic_bp.route('/home', strict_slashes=False)
@login_required
def home():
    return render_template('generic/home.html')


@generic_bp.route('/dashboard')
@login_required
def dashboard():
    return render_template('dashboard.html')

# Alternate /health route to provide GET API approach
@generic_bp.route('/health', methods=['GET'])
def health():
    return jsonify({
        "status": "healthy"
    }), 200