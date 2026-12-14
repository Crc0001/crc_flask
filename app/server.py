"""生产入口共用的配置校验和 Waitress 启动逻辑。"""

from waitress import serve

from app import create_app
from app.config import Config
from app.services.connection_guard import create_guarded_server


def create_production_app(role):
    """先确认角色和必填配置，避免无效部署触发数据库初始化。"""
    problems = []
    if Config.APP_ROLE != role:
        problems.append(f"HWISHAI_APP_ROLE 与启动入口不一致，当前入口需要 {role}")
    if not Config.SECRET_KEY_EXPLICIT:
        problems.append("SECRET_KEY 未显式配置（会话密钥不可随机兜底）")
    if not Config.SQLALCHEMY_DATABASE_URI_EXPLICIT or not Config.SQLALCHEMY_DATABASE_URI:
        problems.append("SQLALCHEMY_DATABASE_URI 未显式配置（数据库连接）")
    if role == "client":
        if not Config.HWISHAI_API_BASE_URL_EXPLICIT or not Config.HWISHAI_API_BASE_URL:
            problems.append("HWISHAI_API_BASE_URL 未显式配置（我方服务地址）")
        if not Config.HWISHAI_API_TOKEN_EXPLICIT or not Config.HWISHAI_API_TOKEN:
            problems.append("HWISHAI_API_TOKEN 未显式配置（机器令牌）")
    if problems:
        print("[ERROR] 生产配置不完整，拒绝启动：", flush=True)
        for problem in problems:
            print(f"  - {problem}", flush=True)
        if role == "client":
            print("请先运行 04_configure.py 生成 instance\\config.py（或补齐环境变量）后再启动。",
                  flush=True)
        else:
            print("请检查运行角色、instance\\config.py 和环境变量后再启动。", flush=True)
        raise SystemExit(1)
    return create_app()


def serve_production(app):
    role = app.config["APP_ROLE"]
    host = app.config["SERVER_HOST"]
    port = int(app.config["SERVER_PORT"])
    threads = 8 if role == "client" else 4
    print(f"[HwishAI] {role} 服务启动: http://{host}:{port}", flush=True)
    serve(app, host=host, port=port, threads=threads, _server=create_guarded_server)
