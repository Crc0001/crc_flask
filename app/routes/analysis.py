from flask import Blueprint, current_app, render_template, request, jsonify
from datetime import datetime, timedelta
from collections import Counter, defaultdict
from app.models.sample import Sample
from app.extensions import db

# 首先定义蓝图
analysis_bp = Blueprint("analysis", __name__, url_prefix="/analysis")
_MAX_PERIODS = 366
_DISTRIBUTION_LIMIT = 8
_SERIES_LIMIT = 5


def get_time_key(dt, granularity):
    """按粒度返回时间字符串"""
    if granularity == "day":
        return dt.strftime("%Y-%m-%d")
    elif granularity == "week":
        year, week, _ = dt.isocalendar()
        return f"{year}-W{week:02d}"
    elif granularity == "month":
        return dt.strftime("%Y-%m")
    return dt.strftime("%Y-%m-%d")


@analysis_bp.context_processor
def inject_now():
    """向模板注入当前时间"""
    return {'now': datetime.now(), 'timedelta': timedelta}


@analysis_bp.route("/", methods=["GET"])
def index():
    # 默认统计包含当天在内的最近 30 天。
    today = datetime.now()
    default_start = today - timedelta(days=29)

    # 获取查询参数或使用默认值
    chart_type = request.args.get("type", "strain")
    granularity = request.args.get("granularity", "day")
    start_date = request.args.get("start_date", default_start.strftime("%Y-%m-%d"))
    end_date = request.args.get("end_date", today.strftime("%Y-%m-%d"))

    return render_template(
        "analysis/index.html",
        chart_type=chart_type,
        granularity=granularity,
        start_date=start_date,
        end_date=end_date
    )


def _date_range(start, end):
    try:
        start_date = datetime.strptime(start, "%Y-%m-%d") if start else None
    except ValueError as exc:
        raise ValueError("开始时间格式错误") from exc
    try:
        end_date = datetime.strptime(end, "%Y-%m-%d") if end else None
        end_exclusive = end_date + timedelta(days=1) if end_date else None
    except (ValueError, OverflowError) as exc:
        raise ValueError("结束时间格式错误") from exc
    if start_date and end_date and start_date > end_date:
        raise ValueError("开始日期不能晚于结束日期")
    return start_date, end_date, end_exclusive


def _saved_records(start, end_exclusive, *columns):
    query = db.session.query(Sample.last_detect_time, *columns)
    query = query.filter(Sample.last_detect_time.isnot(None))
    if start:
        query = query.filter(Sample.last_detect_time >= start)
    if end_exclusive:
        query = query.filter(Sample.last_detect_time < end_exclusive)
    return query.yield_per(1000)


def _dashboard_periods(start, end, granularity):
    if granularity == "month":
        first = start.year * 12 + start.month - 1
        last = end.year * 12 + end.month - 1
        if last - first + 1 <= _MAX_PERIODS:
            return [get_time_key(datetime(index // 12, index % 12 + 1, 1), granularity)
                    for index in range(first, last + 1)]
    else:
        step = 1
        if granularity == "week":
            start -= timedelta(days=start.weekday())
            step = 7
        count = (end - start).days // step + 1
        if count <= _MAX_PERIODS:
            return [get_time_key(start + timedelta(days=index * step), granularity)
                    for index in range(count)]
    raise ValueError(f"时间范围超过 {_MAX_PERIODS} 个统计周期，请缩短日期范围或改用更大的时间粒度")


def _category_charts(period_counts, totals, other_label, missing_label):
    aggregate = Counter()
    for period in period_counts:
        aggregate.update(period)
    ranked = sorted((name for name in aggregate if name is not None),
                    key=lambda name: (-aggregate[name], name))
    missing = aggregate[None]

    distribution_names = ranked[:_DISTRIBUTION_LIMIT]
    distribution = [{"label": name, "count": aggregate[name], "kind": "named"}
                    for name in distribution_names]
    other_count = sum(aggregate[name] for name in ranked[_DISTRIBUTION_LIMIT:])
    if other_count:
        distribution.append({"label": other_label, "count": other_count, "kind": "other"})
    if missing:
        distribution.append({"label": missing_label, "count": missing, "kind": "missing"})

    series_names = ranked[:_SERIES_LIMIT]
    series = [{"label": name, "kind": "named", "data": [period[name] for period in period_counts]}
              for name in series_names]
    if len(ranked) > _SERIES_LIMIT:
        series.append({
            "label": other_label,
            "kind": "other",
            "data": [total - period[None] - sum(period[name] for name in series_names)
                     for total, period in zip(totals, period_counts)],
        })
    if missing:
        series.append({"label": missing_label, "kind": "missing",
                       "data": [period[None] for period in period_counts]})
    return distribution, series, len(ranked), missing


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
        start_date, end_date, end_exclusive = _date_range(start, end)
        labels = _dashboard_periods(start_date, end_date, granularity)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    indexes = {label: index for index, label in enumerate(labels)}
    totals = [0] * len(labels)
    strains_by_period = [Counter() for _ in labels]
    locations_by_period = [Counter() for _ in labels]
    try:
        for detected_at, strain, location in _saved_records(
            start_date, end_exclusive, Sample.final_strain_name, Sample.collect_location
        ):
            index = indexes[get_time_key(detected_at, granularity)]
            totals[index] += 1
            strains_by_period[index][(strain or "").strip() or None] += 1
            locations_by_period[index][(location or "").strip() or None] += 1
    except Exception:
        current_app.logger.exception("趋势分析统计查询失败")
        return jsonify({"error": "统计数据加载失败，请稍后重试"}), 500

    strains, strain_series, strain_count, missing_strain = _category_charts(
        strains_by_period, totals, "其他菌种", "菌种未填写"
    )
    locations, location_series, location_count, missing_location = _category_charts(
        locations_by_period, totals, "其他地点", "地点未填写"
    )
    return jsonify({
        "labels": labels,
        "totals": totals,
        "strains": strains,
        "locations": locations,
        "series": {"strain": strain_series, "location": location_series},
        "summary": {
            "total": sum(totals),
            "strain_count": strain_count,
            "location_count": location_count,
            "missing_strain": missing_strain,
            "missing_location": missing_location,
            "active_periods": sum(total > 0 for total in totals),
        },
    })


@analysis_bp.route("/data", methods=["GET"])
def analysis_data():
    stat_type = request.args.get("type", "strain")
    granularity = request.args.get("granularity", "day")
    try:
        start_date, _, end_exclusive = _date_range(
            request.args.get("start_date"), request.args.get("end_date")
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        if stat_type == "strain":
            field, fallback = Sample.final_strain_name, "未知菌种"
        else:
            field, fallback = Sample.collect_location, "未知地点"

        stat = defaultdict(Counter)
        for detected_at, name in _saved_records(start_date, end_exclusive, field):
            stat[get_time_key(detected_at, granularity)][name or fallback] += 1

        time_keys = sorted(stat.keys())
        all_keys = sorted({k for day in stat.values() for k in day.keys()})

        datasets = []
        for k in all_keys:
            datasets.append({
                "label": k,
                "data": [stat[tk].get(k, 0) for tk in time_keys],
            })

        return jsonify({
            "labels": time_keys,
            "datasets": datasets
        })

    except Exception as e:
        current_app.logger.error("趋势分析数据处理失败: %s", e, exc_info=True)
        return jsonify({"error": "服务器内部错误"}), 500
