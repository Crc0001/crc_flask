# -*- coding: utf-8 -*-
"""03 - 初始化客户空库：建库、建应用账号、导入空表结构（零业务数据）。

前置：客户机器已装 MySQL 8（root 密码已知）。本脚本用 MySQL 自带 mysql.exe 执行。
用法：C:\\HwishAI\\venv\\Scripts\\python.exe 03_init_mysql.py
"""
import getpass
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from deploy_client.mysql_credentials import _option_value, _restrict_defaults_file
except ModuleNotFoundError:
    from mysql_credentials import _option_value, _restrict_defaults_file

DB_NAME = "crc_ai"
APP_USER = "hwishai_app"
SCHEMA_FILE = Path(__file__).resolve().parent / "init_empty_db.sql"


def find_mysql():
    candidates = [
        r"C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe",
        r"C:\Program Files\MySQL\MySQL Server 8.4\bin\mysql.exe",
        r"C:\Program Files (x86)\MySQL\MySQL Server 8.0\bin\mysql.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    # PATH 里找
    import shutil
    found = shutil.which("mysql")
    return found


def run_mysql(mysql, database, stdin_bytes, root_password):
    descriptor, name = tempfile.mkstemp(prefix="hwishai-mysql-", suffix=".cnf")
    path = Path(name)
    os.close(descriptor)
    try:
        # Restrict the empty file before placing a password in it. chmod alone
        # does not remove inherited read permissions on Windows.
        _restrict_defaults_file(path)
        path.write_text("[client]\nuser=root\npassword=" + _option_value(root_password) + "\n",
                        encoding="utf-8")
        env = dict(os.environ)
        env.pop("MYSQL_PWD", None)
        command = [mysql, f"--defaults-extra-file={path}", "-uroot", "--host=localhost",
                   "--default-character-set=utf8mb4"]
        if database:
            command.append(database)
        proc = subprocess.run(
            command, input=stdin_bytes, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env,
        )
    finally:
        path.unlink(missing_ok=True)
    if proc.returncode != 0:
        # Raw SQL diagnostics can repeat IDENTIFIED BY values. Report only the
        # diagnostic code so deployment errors never echo supplied credentials.
        error = re.search(r"ERROR\s+\d+(?:\s+\([A-Z0-9]+\))?",
                          proc.stderr.decode("utf-8", errors="replace"))
        print("[ERROR] mysql 执行失败：" + (error.group(0) if error else f"退出码 {proc.returncode}"))
        sys.exit(1)


def main():
    mysql = find_mysql()
    if not mysql:
        print("[ERROR] 未找到 mysql.exe，请先安装 MySQL 8（Server 组件）并确保 root 可登录。")
        input("按回车退出...")
        sys.exit(1)
    print("使用 mysql.exe:", mysql)

    root_password = getpass.getpass("请输入 MySQL root 密码: ")

    app_password = getpass.getpass("为应用设置数据库密码（建议字母数字组合）: ")
    app_password2 = getpass.getpass("再次输入确认: ")
    if not app_password or app_password != app_password2:
        print("[ERROR] 两次输入的密码不一致。")
        sys.exit(1)
    if any(ch in app_password for ch in ("'", '"', "\\", ";")):
        print("[ERROR] 密码不能包含引号、反斜杠或分号。")
        sys.exit(1)

    setup_sql = (
        f"CREATE DATABASE IF NOT EXISTS {DB_NAME} "
        f"CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n"
        f"CREATE USER IF NOT EXISTS '{APP_USER}'@'localhost' IDENTIFIED BY '{app_password}';\n"
        f"CREATE USER IF NOT EXISTS '{APP_USER}'@'127.0.0.1' IDENTIFIED BY '{app_password}';\n"
        # SQLAlchemy 首启建表后单独创建索引，需 CREATE+INDEX；结构迁移由管理员显式执行。
        f"GRANT SELECT,INSERT,UPDATE,DELETE,CREATE,INDEX "
        f"ON {DB_NAME}.* TO '{APP_USER}'@'localhost';\n"
        f"GRANT SELECT,INSERT,UPDATE,DELETE,CREATE,INDEX "
        f"ON {DB_NAME}.* TO '{APP_USER}'@'127.0.0.1';\n"
        f"FLUSH PRIVILEGES;\n"
    )
    print("创建数据库与账号 ...")
    run_mysql(mysql, "", setup_sql.encode("utf-8"), root_password)

    if not SCHEMA_FILE.exists():
        print("[ERROR] 缺少 init_empty_db.sql")
        sys.exit(1)
    print("导入空表结构（零数据）...")
    run_mysql(mysql, DB_NAME, SCHEMA_FILE.read_bytes(), root_password)

    print("")
    print(f"[完成] 数据库 {DB_NAME} 已就绪：应用账号 {APP_USER}，业务表已建（无任何数据）。")
    print("请把上面设置的【应用数据库密码】填到 04_configure.py 里。")
    input("按回车退出...")


if __name__ == "__main__":
    main()
