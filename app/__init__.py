# region app setup

# add required OS and system modules to work with directory paths
import sys
import os
import logging

#Add project root to Python path (required to allow import from sibling directories in directory structure)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# Import required items to work with data and other app items
from flask import Flask, render_template, request, url_for

#Create an instance of the app
app = Flask(__name__)


# Endregion app setup

# region app routes

#import routes after app creation to prevent circular imports
#from app import routes

# Import Routes for application
from app.routes.generic_routes import generic_bp
app.register_blueprint(generic_bp)

# endregion app routes

#added for Gunicorn to run (on Render hosting) - includes database seeding if required
application = app

#region main app runner
if __name__ =='__main__':
    app.run(debug=True)
