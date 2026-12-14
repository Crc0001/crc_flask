"""我方模型机生产启动入口（waitress）。

使用方式：
    python run_vendor.py

端口与监听地址来自配置（SERVER_HOST/SERVER_PORT，默认 127.0.0.1:8355）。
仅在本机/内网运行，对外出口由云中继（frp/Caddy）负责，勿直接暴露公网。

安全策略：生产模式拒绝使用随机兜底的会话密钥与默认数据库连接，
必须由 instance\\config.py（或环境变量）显式提供。
"""
import os

os.environ.setdefault("HWISHAI_APP_ROLE", "vendor")

from app.server import create_production_app, serve_production

app = create_production_app("vendor")

if __name__ == "__main__":
    serve_production(app)
