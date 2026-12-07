from flask import Blueprint, current_app, render_template, url_for
from flask_login import current_user

from app.models.user import AuditLog

main_bp = Blueprint("main", __name__)


_MODULES = (
    {"permission": "ai_detection", "endpoint": "ai_detection.ai_detection", "icon": "scan",
     "name": "图像鉴定", "description": "从培养皿图像开始，查看菌种候选", "action": "开始菌种检测"},
    {"permission": "strain_showcase", "endpoint": "strain_showcase.index", "icon": "book",
     "name": "菌种知识库", "description": "查询本地录入的菌种资料", "action": "进入菌种知识库"},
    {"permission": "strain_db", "endpoint": "strain_db.index", "icon": "database",
     "name": "菌种数据库", "description": "查询和管理菌种检测后保存的记录", "action": "查看菌种数据库"},
    {"permission": "analysis", "endpoint": "analysis.index", "icon": "chart",
     "name": "趋势分析", "description": "观察菌种、时间与采样地点分布", "action": "查看趋势分析"},
    {"permission": "card_analysis", "endpoint": "card_analysis.index", "icon": "dna", "vendor_only": True,
     "name": "耐药基因分析", "description": "检索 CARD 资料并分析目标序列", "action": "进入耐药基因分析"},
)

# Only web business actions with an explicit account identity belong in this feed.
_ACTIVITY = {
    "detect_submit": (("ai_detection",), "完成图像鉴定", "scan", "ai_detection.ai_detection"),
    "report_pdf": (("ai_detection",), "导出检测报告", "package", "ai_detection.ai_detection"),
    "report_save": (("ai_detection", "strain_db"), "录入检测报告", "database", "strain_db.index"),
    "sample_edit": (("strain_db",), "更新菌种记录", "database", "strain_db.index"),
    "sample_delete": (("strain_db",), "删除样品记录", "database", "strain_db.index"),
    "card_analyze": (("card_analysis",), "完成序列分析", "dna", "card_analysis.index"),
}


@main_bp.route("/")
def index():
    vendor = current_app.config.get("APP_ROLE") == "vendor"
    modules = [dict(module, url=url_for(module["endpoint"])) for module in _MODULES
               if (vendor or not module.get("vendor_only"))
               and current_user.has_perm(module["permission"])]
    permissions = {module["permission"] for module in modules}
    visible_actions = {action: value for action, value in _ACTIVITY.items()
                       if set(value[0]) <= permissions}
    activities = []
    if visible_actions:
        logs = (AuditLog.query.filter(
            AuditLog.username == current_user.username,
            AuditLog.created_at >= current_user.created_at,
            AuditLog.action.in_(visible_actions),
        ).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(5).all())
        for log in logs:
            _, title, activity_icon, endpoint = visible_actions[log.action]
            activities.append({"title": title, "detail": log.detail or "已记录本次操作",
                               "icon": activity_icon, "url": url_for(endpoint),
                               "time": log.created_at})
    return render_template("index.html", home_modules=modules, home_activities=activities)
