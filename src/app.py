"""Flask 应用工厂。"""
from flask import Flask

from .config import Config


def create_app() -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)
    app.json.ensure_ascii = False

    from .routes import bp

    app.register_blueprint(bp)
    return app
