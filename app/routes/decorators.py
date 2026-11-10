from functools import wraps
from flask import abort
from flask_login import current_user


def admin_required(f):
    """Used to ensure route requires an admin role"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(401) #Unauthorised action
        if current_user.role != 'admin':
            abort(403) #Forbidden
        return f(*args, **kwargs)
    return decorated_function

def engineer_required(f):
    """Requires the user to be admin or engineer role"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(401) #Unauthorised action
        if current_user.role not in ['engineer','admin']:
            abort(403) #Forbidden
        return f(*args, **kwargs)
    return decorated_function


def role_required(roles):
    """Decorator to require a specific role(s) for the route"""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(401) #Unauthorised action
            if current_user.role not in roles:
                abort(403) #Forbidden
            return f(*args, **kwargs)
        return decorated_function
    return decorator