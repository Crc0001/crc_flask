"""按进程角色装配蓝图，读取配置或运行离线工具时无需加载视图。"""

from app.config import APP_ROLE


def register_blueprints(app):
    """按固定顺序注册路由，返回需要同名功能权限的蓝图。"""
    from .admin_accounts import admin_accounts_bp
    from .admin_console import admin_console_bp
    from .ai_detection import ai_detection_bp
    from .analysis import analysis_bp
    from .auth import auth_bp
    from .health import health_bp
    from .main import main_bp
    from .remote_api import remote_api_bp
    from .strain_db import strain_db_bp
    from .strain_showcase import strain_showcase_bp

    # 管理控制台按角色校验，机器 API 按令牌校验。
    for blueprint in (main_bp, auth_bp, health_bp, admin_accounts_bp, admin_console_bp, remote_api_bp):
        app.register_blueprint(blueprint)

    features = [ai_detection_bp, strain_db_bp, analysis_bp, strain_showcase_bp]
    if APP_ROLE == "vendor":
        # 只在厂家端加载这些蓝图及其可选依赖。
        from .card_analysis import card_analysis_bp
        from .maldi_matching import maldi_matching_bp

        features.extend((maldi_matching_bp, card_analysis_bp))

    for blueprint in features:
        app.register_blueprint(blueprint)
    return frozenset(blueprint.name for blueprint in features)
