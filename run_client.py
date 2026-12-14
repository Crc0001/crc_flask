"""客户本地生产启动入口（waitress + Windows 服务）。

使用方式：
    venv\\Scripts\\python.exe run_client.py

端口与监听地址来自配置（SERVER_HOST/SERVER_PORT，默认 0.0.0.0:8856），
也可用环境变量 SERVER_PORT 覆盖。此入口不依赖 torch/模型，仅跑 client 业务。

安全策略：生产模式拒绝使用默认/随机兜底的密钥与连接配置，
必须由 04_configure.py 生成的 instance\\config.py（或环境变量）显式提供。
"""
import os

os.environ.setdefault("HWISHAI_APP_ROLE", "client")

from app.server import create_production_app, serve_production

app = create_production_app("client")

if __name__ == "__main__":
    serve_production(app)
