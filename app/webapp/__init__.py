import os

import jobstore
from flask import Flask, render_template

from webapp.routes import bp


def create_app() -> Flask:
    app = Flask(__name__)
    os.makedirs(app.instance_path, exist_ok=True)
    url = jobstore.database_url()
    if url:
        from webapp.import_local import import_local

        app.config["DATABASE"] = url
        app.config["RESUMES_DIR"] = "db://resumes"
        import_local(url, app.instance_path)  # first run only
        jobstore.release()
    else:
        app.config["DATABASE"] = os.path.join(app.instance_path, "matches.db")
        app.config["RESUMES_DIR"] = os.path.join(app.instance_path, "resumes")
    app.register_blueprint(bp)
    app.register_error_handler(404, lambda e: (render_template("404.html"), 404))
    return app
