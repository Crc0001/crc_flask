"""会话访问控制、CSRF、错误响应和浏览器安全策略。"""

import hmac
import secrets

from flask import abort, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user

from app.config import Config


# 无需登录会话的端点（remote_api 用 Token 自管鉴权；healthz 公开供探活）
_PUBLIC_ENDPOINTS = {"static", "auth.login", "auth.logout", "health.healthz"}


def register_request_handlers(app, protected_blueprints):
    """按登录、功能权限、CSRF 的顺序检查请求。"""
    def _get_csrf_token():
        """会话级 CSRF Token（登录成功后保持不变，便于前端 meta 标签复用）。"""
        token = session.get("_csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["_csrf_token"] = token
        return token

    app.jinja_env.globals["csrf_token"] = _get_csrf_token

    def _get_csp_nonce():
        nonce = request.environ.get("hwishai.csp_nonce")
        if nonce is None:
            nonce = secrets.token_urlsafe(24)
            request.environ["hwishai.csp_nonce"] = nonce
        return nonce

    app.jinja_env.globals["csp_nonce"] = _get_csp_nonce

    @app.before_request
    def _require_login():
        # 页面与业务 API 统一要求登录会话；/api/v1/* 走 Token 鉴权
        if (request.endpoint is None and request.path.startswith("/api/")
                and getattr(request.routing_exception, "code", None) == 404):
            return None
        if request.endpoint in _PUBLIC_ENDPOINTS:
            return None
        if request.endpoint and request.endpoint.startswith("remote_api."):
            return None
        if current_user.is_authenticated:
            # 首次登录/被重置密码后强制改密：除改密/登出/静态资源外一律拦截
            if getattr(current_user, "must_change_password", False):
                if request.endpoint not in (
                    "auth.change_password",
                    "auth.logout",
                    "static",
                    "health.healthz",
                ):
                    if request.path.startswith("/api/"):
                        return jsonify({
                            "success": False,
                            "message": "首次登录或密码被重置，请先修改密码",
                        }), 403
                    return redirect(url_for("auth.change_password"))
            return None
        if request.path.startswith("/api/"):
            return jsonify({"success": False, "message": "未登录或会话已过期"}), 401
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))

    @app.before_request
    def _check_permission():
        """功能权限拦截：页面/业务 API 按蓝图对应权限码校验（管理控制台走角色校验）。"""
        if not current_user.is_authenticated:
            return None
        if not request.endpoint:
            return None
        code = request.blueprint
        if code not in protected_blueprints:
            return None
        from app.models.user import user_has_permission
        if user_has_permission(current_user, code):
            return None
        if request.path.startswith("/api/"):
            return jsonify({"success": False, "message": "无权限访问该功能"}), 403
        abort(403)

    @app.before_request
    def _csrf_protect():
        """CSRF 防护：状态变更请求必须携带会话 CSRF Token（表单域 csrf_token 或
        X-CSRF-Token 头，前端全局 fetch 包装会自动注入）。

        豁免：GET/HEAD/OPTIONS；static/healthz；remote_api（Bearer 自管）。
        会话认证的业务 /api/* 与普通表单统一校验 Token；浏览器明确标记为跨站的请求拒绝。
        """
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        if not request.endpoint:
            return None
        if request.endpoint in ("static", "health.healthz"):
            return None
        if request.endpoint.startswith("remote_api."):
            return None
        if (request.endpoint == "ai_detection.save_detection_report"
                and request.mimetype == "multipart/form-data"
                and request.max_content_length == Config.MAX_CONTENT_LENGTH):
            from app.services.report_evidence import REPORT_SAVE_MAX_BYTES

            # A saved report can include two independently bounded images and the original TXT.
            request.max_content_length = REPORT_SAVE_MAX_BYTES
        # HTTPS 中继可能通过 HTTP 访问本机；不把浏览器 Origin 与上游 WSGI URL 比较，
        # 也不自行信任 X-Forwarded-*。会话 Token 是主要校验依据。
        cross_site = request.headers.get("Sec-Fetch-Site", "").lower() == "cross-site"
        expected = session.get("_csrf_token") or ""
        supplied = (
            request.headers.get("X-CSRF-Token")
            or request.form.get("csrf_token")
            or ""
        )
        if (not cross_site and expected and supplied
                and hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))):
            return None

        if request.path.startswith(("/api/", "/admin/", "/strain_db/")):
            message = "请求来源校验失败，请从系统页面重试" if cross_site else "页面已过期，请刷新后重试"
            return jsonify({"success": False, "message": message}), 403 if cross_site else 400
        return render_template("403.html"), 403

    @app.errorhandler(403)
    def _forbidden(error):
        return render_template("403.html"), 403

    @app.errorhandler(413)
    def _too_large(error):
        if request.path.startswith("/api/"):
            return jsonify({
                "success": False,
                "message": "上传内容过大（超过服务器大小限制），请压缩或更换图片",
            }), 413
        return render_template("413.html"), 413

    @app.errorhandler(404)
    def _not_found(error):
        if request.path.startswith("/api/"):
            return jsonify({"success": False, "message": "接口不存在"}), 404
        return render_template("404.html"), 404

    @app.after_request
    def _security_headers(response):
        """统一安全响应头（调研报告 V-01/L-08）：阻断 MIME 嗅探、限制嵌入与对象加载。"""
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        # Chart/Motion 均为本地资源；现有内联脚本以逐请求 nonce 授权。
        # 保留 style 内联兼容旧表单及动态样式、远程知识库图片仅在 img-src 放行。
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{_get_csp_nonce()}'; "
            "script-src-attr 'none'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob: http: https:; "
            "connect-src 'self'; "
            "font-src 'self' data:; "
            "object-src 'none'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'",
        )
        return response
