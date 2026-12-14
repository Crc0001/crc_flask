"""首次启动时初始化账号、权限和审计表。"""

import os

from app.config import Config
from app.extensions import db
from app.services.password_policy import password_validation_error


def bootstrap_accounts(app):
    """首次启动自动创建初始账号/权限种子并建账号相关表。

    安全策略（对应调研报告 V-04）：
    - 首次引导成功后写 instance/.bootstrap_done 标记；之后若引导账号被删除，
      拒绝再自动重建（防止"删号+重启=默认口令复活"后门）；
    - 账号不存在且其初始密码未显式配置（环境变量或 instance/config.py）时，
      拒绝创建（不再内置可预知的默认口令）。
    """
    from app.models.user import (
        ROLE_ADMIN,
        ROLE_OPERATOR,
        ROLE_SUPER_ADMIN,
        AuditLog,
        RolePermission,
        User,
        default_role_permissions,
    )

    # 只建账号/权限/审计表（客户端不建知识库等模型表）
    for table in (User.__table__, AuditLog.__table__, RolePermission.__table__):
        table.create(db.engine, checkfirst=True)

    marker_path = os.path.join(app.instance_path, ".bootstrap_done")
    already_bootstrapped = os.path.exists(marker_path)
    # 只有空数据库的首次引导才初始化默认权限。已有账号也作为初始化证据，
    # 避免标记丢失/写失败后把管理员主动清空的角色权限重新授予。
    seed_permissions = (
        not already_bootstrapped
        and User.query.first() is None
        and RolePermission.query.first() is None
    )

    def _ensure_bootstrap_user(username, display_name, role, password, explicit,
                               password_env_key, must_change):
        if User.query.filter_by(username=username).first():
            return
        if already_bootstrapped:
            raise RuntimeError(
                f"引导账号 {username} 不存在，但首次引导已完成（instance/.bootstrap_done 存在）。"
                "为防默认口令复活，已拒绝自动重建；如确需重建，请删除该标记文件、显式配置 "
                f"{password_env_key} 后重启。"
            )
        if not explicit or not password:
            raise RuntimeError(
                f"初始账号 {username} 不存在，且未显式配置其初始密码"
                f"（请设置环境变量 {password_env_key} 或在 instance/config.py 中配置）。"
                "出于安全考虑，系统不再使用内置默认口令创建账号。"
            )
        password_error = password_validation_error(password, username)
        if password_error:
            raise RuntimeError(f"初始账号 {username} 的密码不符合要求：{password_error}")
        user = User(
            username=username,
            display_name=display_name,
            role=role,
            must_change_password=must_change,
        )
        user.set_password(password)
        db.session.add(user)

    _ensure_bootstrap_user(
        app.config.get("BOOTSTRAP_SUPERADMIN_USERNAME", "hwishai"),
        "HwishAI 厂家",
        ROLE_SUPER_ADMIN,
        app.config.get("BOOTSTRAP_SUPERADMIN_PASSWORD", ""),
        app.config.get("BOOTSTRAP_SUPERADMIN_PASSWORD_EXPLICIT", False),
        "BOOTSTRAP_SUPERADMIN_PASSWORD",
        must_change=False,
    )
    _ensure_bootstrap_user(
        app.config.get("BOOTSTRAP_ADMIN_USERNAME", "admin"),
        "客户管理员",
        ROLE_ADMIN,
        app.config.get("BOOTSTRAP_ADMIN_PASSWORD", ""),
        app.config.get("BOOTSTRAP_ADMIN_PASSWORD_EXPLICIT", False),
        "BOOTSTRAP_ADMIN_PASSWORD",
        must_change=True,
    )

    db.session.commit()

    # 权限种子：admin / operator 仅空库首次给默认权限；空权限是有效的授权状态。
    include_maldi = Config.APP_ROLE == "vendor"
    if seed_permissions:
        for role in (ROLE_ADMIN, ROLE_OPERATOR):
            for code in default_role_permissions(include_maldi=include_maldi):
                db.session.add(RolePermission(role=role, permission=code))
    db.session.commit()

    # 标记首次引导已完成（写失败不阻断启动，仅失去"防复活"保护）
    try:
        os.makedirs(app.instance_path, exist_ok=True)
        with open(marker_path, "w", encoding="utf-8") as f:
            f.write("bootstrapped\n")
    except OSError:
        pass
