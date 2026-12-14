"""Authenticated CARD pages and APIs, using the system's existing permissions."""
import hmac
from flask import Blueprint, current_app, jsonify, render_template, request, session
from sqlalchemy.exc import SQLAlchemyError
from app.extensions import db
from app.models.user import audit
from flask_login import current_user
from app.services import card_analysis as service

card_analysis_bp = Blueprint("card_analysis", __name__)


@card_analysis_bp.get("/card_analysis")
def index():
    return render_template("card_analysis.html")


def _error(exc):
    if isinstance(exc, ValueError):
        return jsonify(success=False, message=str(exc)), 400
    db.session.rollback()
    current_app.logger.exception("CARD request failed")
    return jsonify(success=False, message="CARD 数据暂不可用，请检查导入状态或联系管理员"), 503


@card_analysis_bp.get("/api/card/stats")
def stats():
    try:
        return jsonify(success=True, **service.stats())
    except SQLAlchemyError as exc:
        return _error(exc)


@card_analysis_bp.get("/api/card/knowledge")
def knowledge():
    try:
        if any(len(value) > 200 for value in request.args.values()):
            raise ValueError("查询条件过长")
        page = int(request.args.get("page", 1))
        if not 1 <= page <= 100000:
            raise ValueError("页码无效")
        return jsonify(success=True, **service.knowledge(request.args, page=page))
    except (ValueError, SQLAlchemyError) as exc:
        return _error(exc)


@card_analysis_bp.get("/api/card/gene/<path:aro>")
def gene_detail(aro):
    try:
        if len(aro) > 32:
            raise ValueError("ARO 编号无效")
        detail = service.gene_detail(aro)
        if detail is None:
            return jsonify(success=False, message="未找到该 ARO"), 404
        return jsonify(success=True, gene=detail)
    except (ValueError, SQLAlchemyError) as exc:
        return _error(exc)


@card_analysis_bp.post("/api/card/analyze")
def analyze():
    expected = session.get("_csrf_token") or ""
    supplied = request.headers.get("X-CSRF-Token") or ""
    if not expected or not hmac.compare_digest(expected, supplied):
        return jsonify(success=False, message="页面已过期，请刷新后重试"), 403
    if request.content_length and request.content_length > service.MAX_TEXT_BYTES + 2048:
        return jsonify(success=False, message="序列请求过大"), 413
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(success=False, message="请提交 JSON 格式的序列"), 400
    try:
        service.parse_sequence(data.get("sequence"))
    except ValueError as exc:
        return _error(exc)
    if not service.ANALYSIS_LOCK.acquire(blocking=False):
        return jsonify(success=False, message="已有序列正在分析，请稍后重试"), 429
    try:
        result = service.analyze(data.get("sequence"))
        audit("card_analyze", "CARD %s; %s; length=%d; hits=%d" % (
            result["version"], result["type"], result["length"], len(result["hits"])),
              username=current_user.username, ip=request.remote_addr)
        return jsonify(success=True, **result)
    except Exception as exc:
        return _error(exc)
    finally:
        service.ANALYSIS_LOCK.release()
