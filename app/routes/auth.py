from datetime import datetime

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db, login_manager
from app.models.user import User, audit, is_locked, register_login_failure
from app.services.rate_limit import limiter
from app.services.password_policy import password_validation_error

auth_bp = Blueprint("auth", __name__)

# 进程初始化时只生成一次，与新账号使用同一 Werkzeug 默认算法；未知账号也执行慢哈希。
_DUMMY_PASSWORD_HASH = generate_password_hash("invalid-account-placeholder")

login_manager.login_view = "auth.login"
login_manager.login_message = "请先登录"


@login_manager.user_loader
def load_user(user_id):
    try:
        user = db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None
    if user is None or not user.is_active:
        # 停用/删除账号后同时撤销现有会话和 remember cookie，避免重新启用时旧会话复活。
        for key in ("_user_id", "_fresh", "_id", "_remember_seconds"):
            session.pop(key, None)
        session["_remember"] = "clear"
        return None
    return user


def _safe_next(target):
    """只允许站内相对路径跳转，防开放重定向。

    同时拒绝含反斜杠的值（浏览器会把路径中的 \\ 归一化为 /，
    `/\\evil.com` 会变成协议相对跳转）。
    """
    if not target:
        return None
    if "\\" in target or "://" in target or target.startswith("//"):
        return None
    return target if target.startswith("/") else "/"


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.index"))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        remember = request.form.get("remember") == "1"

        user = User.query.filter_by(username=username).first()
        if user:
            password_matches = user.check_password(password)
        else:
            check_password_hash(_DUMMY_PASSWORD_HASH, password)
            password_matches = False
        locked = bool(user and is_locked(user))

        if not user or not password_matches or locked or not user.is_active:
            # 限流仅统计失败尝试（成功登录不计入，避免正常使用被误伤）
            fail_limit, fail_window = current_app.config.get("LOGIN_RATE_FAIL_PER_USER", (60, 300))
            fail_key = f"login:fail:{request.remote_addr}:{username}"
            if not limiter.allow(fail_key, fail_limit, fail_window):
                flash("该账号失败次数过多，请稍后再试", "error")
                return render_template("auth/login.html", next_url=request.args.get("next"))

            per_ip_limit, per_ip_window = current_app.config.get("LOGIN_RATE_PER_IP", (200, 60))
            if not limiter.allow(f"login:ip:{request.remote_addr}", per_ip_limit, per_ip_window):
                flash("尝试过于频繁，请稍后再试", "error")
                return render_template("auth/login.html", next_url=request.args.get("next"))

            if user and not password_matches and not locked:
                register_login_failure(user)
                became_locked = is_locked(user)
                db.session.commit()
                audit("login_failed", f"密码错误：{username}", username=username,
                      ip=request.remote_addr)
                if became_locked:
                    audit("account_locked", f"账号进入临时锁定：{username}（连续登录失败达到上限）",
                          username=username, ip=request.remote_addr)
            elif user:
                # 锁定期间不延长 locked_until；停用/锁定仍记录审计，但不暴露账号状态。
                audit("login_failed", f"登录被拒绝（账号停用或临时锁定）：{username}",
                      username=username, ip=request.remote_addr)
            flash("用户名或密码错误", "error")
            return render_template("auth/login.html", next_url=request.args.get("next"))

        # 会话固定防御：登录成功即轮换会话；保留 CSRF Token 以便页面继续使用
        csrf_token = session.get("_csrf_token")
        session.clear()
        if csrf_token:
            session["_csrf_token"] = csrf_token

        login_user(user, remember=remember)
        user.login_failed_count = 0
        user.locked_until = None
        user.last_login_at = datetime.now()
        db.session.commit()
        audit("login", f"登录成功：{username}", username=username,
              ip=request.remote_addr)

        if user.must_change_password:
            return redirect(url_for("auth.change_password"))

        next_url = _safe_next(request.args.get("next"))
        return redirect(next_url or url_for("main.index"))

    return render_template("auth/login.html", next_url=request.args.get("next"))


@auth_bp.route("/logout")
def logout():
    if current_user.is_authenticated:
        audit("logout", f"退出登录：{current_user.username}",
              username=current_user.username, ip=request.remote_addr)
    logout_user()
    return redirect(url_for("auth.login"))


@auth_bp.route("/change_password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        old_password = request.form.get("old_password") or ""
        new_password = request.form.get("new_password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        if not current_user.check_password(old_password):
            flash("当前密码不正确", "error")
            return render_template("auth/change_password.html")
        password_error = password_validation_error(new_password, current_user.username)
        if password_error:
            flash(password_error, "error")
            return render_template("auth/change_password.html")
        if new_password != confirm_password:
            flash("两次输入的新密码不一致", "error")
            return render_template("auth/change_password.html")
        if new_password == old_password:
            flash("新密码不能与当前密码相同", "error")
            return render_template("auth/change_password.html")

        current_user.set_password(new_password)
        current_user.must_change_password = False
        db.session.commit()
        audit("change_password", f"修改密码：{current_user.username}",
              username=current_user.username, ip=request.remote_addr)
        flash("密码修改成功", "success")
        return redirect(url_for("main.index"))

    return render_template("auth/change_password.html")
