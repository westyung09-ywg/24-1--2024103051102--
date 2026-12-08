"""Flask 应用工厂。"""
from flask import Flask

from .config import Config


def create_app() -> Flask:
    """创建 Flask 应用并注册路由蓝图；工厂模式便于测试时独立建应用。"""
    # 模板与静态目录相对 src/ 解析，保证从任意工作目录启动都能找到资源
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)
    # 中文直接输出，避免 JSON 被转义成 \uXXXX
    app.json.ensure_ascii = False

    # 延迟导入，避免 routes 与 app 循环依赖
    from .routes import bp

    # 所有页面与 API 统一挂在 main 蓝图下，url_for 使用 main.xxx
    app.register_blueprint(bp)
    return app
