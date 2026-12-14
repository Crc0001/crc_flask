"""Flask 应用工厂。"""

from flask import Flask

from app.bootstrap import bootstrap_accounts as _bootstrap_accounts
from app.config import Config
from app.extensions import db, login_manager
from app.routes import register_blueprints
from app.security import register_request_handlers


def create_app(test_config=None, instance_path=None):
    options = {"instance_path": instance_path} if instance_path is not None else {}
    app = Flask(__name__, **options)
    app.config.from_object(Config)
    if test_config is not None:
        app.config.update(test_config)

    if not app.config.get("SECRET_KEY_EXPLICIT"):
        app.logger.warning(
            "SECRET_KEY 未显式配置，已使用进程级随机密钥（重启后会话失效但不可伪造）。"
            "生产部署请在 instance/config.py 配置随机 SECRET_KEY。"
        )

    db.init_app(app)
    login_manager.init_app(app)

    protected_blueprints = register_blueprints(app)
    register_request_handlers(app, protected_blueprints)

    with app.app_context():
        _bootstrap_accounts(app)

    return app
