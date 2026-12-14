from datetime import datetime, timedelta

from flask import Blueprint, current_app, jsonify, render_template, request

from app.services import analysis as service

analysis_bp = Blueprint("analysis", __name__, url_prefix="/analysis")


@analysis_bp.context_processor
def inject_now():
    """向模板注入当前时间"""
    return {'now': datetime.now(), 'timedelta': timedelta}


@analysis_bp.route("/", methods=["GET"])
def index():
    # 默认统计包含当天在内的最近 30 天。
    default_start, default_end = service.default_dates()

    chart_type = request.args.get("type", "strain")
    granularity = request.args.get("granularity", "day")
    start_date = request.args.get("start_date", default_start)
    end_date = request.args.get("end_date", default_end)

    return render_template(
        "analysis/index.html",
        chart_type=chart_type,
        granularity=granularity,
        start_date=start_date,
        end_date=end_date
    )


@analysis_bp.route("/dashboard", methods=["GET"])
def dashboard_data():
    granularity = request.args.get("granularity", "day")
    if granularity not in ("day", "week", "month"):
        return jsonify({"error": "请选择按天、按周或按月统计"}), 400
    start = request.args.get("start_date")
    end = request.args.get("end_date")
    if not start or not end:
        return jsonify({"error": "请选择开始日期和结束日期"}), 400

    try:
        start_date, end_date, end_exclusive = service.date_range(start, end)
        labels = service.dashboard_periods(start_date, end_date, granularity)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        totals, strains_by_period, locations_by_period = service.dashboard_counts(
            start_date, end_exclusive, labels, granularity
        )
    except Exception:
        current_app.logger.exception("趋势分析统计查询失败")
        return jsonify({"error": "统计数据加载失败，请稍后重试"}), 500

    return jsonify(service.dashboard_payload(
        labels, totals, strains_by_period, locations_by_period
    ))


@analysis_bp.route("/data", methods=["GET"])
def analysis_data():
    stat_type = request.args.get("type", "strain")
    granularity = request.args.get("granularity", "day")
    try:
        start_date, _, end_exclusive = service.date_range(
            request.args.get("start_date"), request.args.get("end_date")
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        return jsonify(service.time_series_data(stat_type, granularity, start_date, end_exclusive))
    except Exception as e:
        current_app.logger.error("趋势分析数据处理失败: %s", e, exc_info=True)
        return jsonify({"error": "服务器内部错误"}), 500
