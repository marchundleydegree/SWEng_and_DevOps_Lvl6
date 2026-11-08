from flask import Blueprint, jsonify, render_template, request, redirect, url_for


# Create a blueprint
generic_bp = Blueprint('generic', __name__)


# Initial route to confirm the application is running
@generic_bp.route('/')
def show_mainpage():
    return jsonify({
        "status": "success",
        "message": "Flask application is running"
    })

# Alternate /health route to provide GET API approach
@generic_bp.route('/health', methods=['GET'])
def health():
    return jsonify({
        "status": "healthy"
    }), 200