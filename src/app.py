"""Flask 应用工厂。"""
from flask import Flask

from .config import Config


def create_app() -> Flask:
    """创建 Flask 应用并注册路由蓝图；工厂模式便于测试时独立建应用。"""
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)
    # 中文直接输出，避免 JSON 被转义成 \uXXXX
    app.json.ensure_ascii = False

    # 延迟导入，避免 routes 与 app 循环依赖
    from .routes import bp

    app.register_blueprint(bp)
    return app
