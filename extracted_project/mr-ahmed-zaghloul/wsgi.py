"""
PythonAnywhere WSGI entry point.
In the PythonAnywhere Web tab, point the WSGI file at this project and use:
    from wsgi import application
"""
import os
from app import app as application
