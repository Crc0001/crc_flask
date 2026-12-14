# 部署现场配置示例：复制本文件为 instance/config.py 并按现场修改。
# 环境变量优先于本文件；未配置的项使用 app/config.py 中的默认值。

# 会话密钥（每台部署必改）：python -c "import secrets;print(secrets.token_hex(32))"
SECRET_KEY = ""  # 必填，留空时生产入口会在连接数据库前退出。

# 数据库连接（客户机：本地 MySQL 业务库；我方：crc_ai 库）
# 例如 mysql+pymysql://user:password@localhost/crc_ai
SQLALCHEMY_DATABASE_URI = ""

# vendor 默认仅本机监听，适用于同机 ngrok/frp/Caddy 中继。
# client 如需局域网访问，可显式设置 SERVER_HOST = "0.0.0.0" 并限制防火墙来源。

# ================= 双端模式 =================
# 环境变量 HWISHAI_APP_ROLE=vendor|client（默认 vendor）

# ================= client 模式：我方服务配置 =================
HWISHAI_API_BASE_URL = ""  # client 必填，填写我方云中继地址（不带结尾斜杠）
HWISHAI_API_TOKEN = ""     # client 必填，与厂家端为本客户签发的令牌配对
HWISHAI_API_TIMEOUT = 300                          # 识别超时（秒）

# ================= vendor 模式：客户端机器令牌白名单 =================
# 未接入客户时保持为空。使用 scripts/manage_vendor_tokens.py 按客户签发并指定权限。
VENDOR_API_TOKENS = {}

# ================= 初始账号（首次启动自动创建，仅首次生效） =================
BOOTSTRAP_SUPERADMIN_USERNAME = "hwishai"
BOOTSTRAP_SUPERADMIN_PASSWORD = ""  # 必填：随机强密码，禁止保留示例口令
BOOTSTRAP_ADMIN_USERNAME = "admin"
BOOTSTRAP_ADMIN_PASSWORD = ""  # 必填：客户管理员首次登录强制改密
