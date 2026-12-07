"""vendor 专用：菌种识别管线（裁皿 → 短边归一化 → 切片选块 → 分类聚合 → 整皿覆盖）。

仅 vendor 模式导入本模块；client 模式不安装 torch/cv2，识别走我方远程 API。

切片选块与训练域对齐逻辑位于 app/services/tile_selection.py（训练/推理共用，
服务器端训练脚本直接复用同一份实现，保证训练/推理同分布）。
"""
import os

import cv2
import numpy as np

from app.extensions import db
from app.models import BacdiveRecord, BacdiveStrainMatch, Strain
from app.services.crop_plate_batch import crop_plate
from app.services.tile_selection import (
    SLICE_CANDIDATE_COUNT,
    SLICE_SIZE,
    normalize_plate_image,
    select_plate_tiles,
    should_slice_image,
    training_view,
)
from app.services.yolo_service import (
    HWISHAI_CLASSIFIER_MODEL,
    classify_images,
    fuse_predictions,
)

ENABLE_PLATE_CROP = True  # 仅对大图启用，并要求培养皿检测达到可信阈值
# 训练域归一化锚点：切片前把皿图短边统一缩放到 1200
# （见 tile_selection.NORMALIZE_SHORT_SIDE），消除用户上传分辨率不一
# （1200x1600 / 3072x4096 / ...）带来的训练/推理分布漂移。
ENABLE_TRAINING_DOMAIN_NORMALIZE = True


def _strain_match_candidates():
    strains = Strain.query.filter(Strain.is_active.is_(True)).all()
    knowledge_records = dict(
        db.session.query(
            BacdiveStrainMatch.strain_id,
            db.func.min(BacdiveStrainMatch.bacdive_record_id),
        )
        .group_by(BacdiveStrainMatch.strain_id)
        .all()
    )
    return [
        {
            "strain_id": strain.id,
            "knowledge_record_id": knowledge_records.get(strain.id),
            "strain_name": strain.name or strain.scientific_name or f"菌种#{strain.id}",
            "scientific_name": strain.scientific_name or "",
            "alias": strain.alias or "",
            "category": strain.category or "",
        }
        for strain in strains
    ]


def _read_image_bgr(image_bytes):
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def _select_detection_image(
    image,
    image_path,
    plate_geometry=None,
    force_slice=False,
):
    """切片候选选择 + 分类 + 聚合（线上推理专用）。

    候选窗口选择（纯 CV 评分）在共享模块 tile_selection.select_plate_tiles 中，
    训练端数据集构建与线上推理共用同一份选块实现。
    """
    detection_image, candidates, selection = select_plate_tiles(
        image,
        plate_geometry=plate_geometry,
        force_slice=force_slice,
        candidate_count=SLICE_CANDIDATE_COUNT,
    )
    if not candidates:
        return detection_image, image_path, None, selection

    # 训练数据是 448x448 切片（HwishAI 预处理统一压成 224x224），
    # 所以切片直接按原尺寸分类即可，无需放大，否则偏离训练分布
    classifications = classify_images([item["image"] for item in candidates])
    risk_order = {"low": 0, "medium": 1, "high": 2}

    def _pick_key(index):
        risk_level = (
            classifications[index].get("input_risk") or {}
        ).get("level", "medium")
        return (
            -float(candidates[index]["content_score"]),
            risk_order.get(risk_level, 1),
            -float(classifications[index].get("confidence", 0.0)),
        )

    # 聚合权重：内容分加权；高风险块视为无效样本，剔除出聚合
    aggregate_weights = []
    for index, item in enumerate(candidates):
        risk_level = (
            classifications[index].get("input_risk") or {}
        ).get("level", "medium")
        aggregate_weights.append(
            0.0 if risk_level == "high" else float(item["content_score"])
        )

    fused_classification = None
    fused_tile_count = 0
    if any(weight > 0 for weight in aggregate_weights):
        fused_tile_count = sum(1 for weight in aggregate_weights if weight > 0)
        fused_classification = fuse_predictions(
            classifications,
            aggregate_weights,
        )

    valid_indices = [
        index for index, weight in enumerate(aggregate_weights) if weight > 0
    ]
    if valid_indices:
        # 内容分已经包含独立菌落比例、粘连、间距和清晰度，直接选最高分展示。
        best_index = max(
            valid_indices,
            key=lambda index: aggregate_weights[index],
        )
    else:
        # 全部高风险：退回原有选块逻辑（内容分 → 风险 → 置信度）
        best_index = min(range(len(classifications)), key=_pick_key)
    best_tile = candidates[best_index]
    best_classification = (
        fused_classification
        if fused_classification is not None
        else classifications[best_index]
    )
    selection_score = (
        0.75 * best_tile["content_score"]
        + 0.25 * float(best_classification.get("confidence", 0.0))
    )
    selection.update({
        "selected_tile": best_tile["name"],
        "selected_colony_count": best_tile.get("colony_count"),
        "selected_merged_component_count": best_tile.get("merged_component_count"),
        "selected_foreground_ratio": round(best_tile.get("foreground_ratio", 0.0), 6),
        "selected_merged_fraction": round(best_tile.get("merged_fraction", 0.0), 6),
        "selected_boundary_fraction": round(best_tile.get("boundary_fraction", 0.0), 6),
        "selected_separation_score": round(best_tile.get("separation_score", 0.0), 6),
        "candidate_colony_counts": [
            item.get("colony_count") for item in candidates
        ],
        "content_score": round(best_tile["content_score"], 6),
        "plate_coverage": round(best_tile["plate_coverage"], 6),
        "selection_score": round(selection_score, 6),
        "confidence": round(float(best_classification.get("confidence", 0.0)), 6),
        "aggregated": fused_classification is not None,
        "aggregated_tiles": fused_tile_count,
    })
    return best_tile["image"], image_path, best_classification, selection


def run_recognition(image_bytes, filename, upload_dir, result_dir, url_builder=None):
    """跑完整识别管线，返回结构化结果。

    url_builder(knowledge_record_id) -> str 或 None：由调用方决定知识库链接形态
    （vendor 网页传 url_for；远程 API 不传，只给 record_id）。
    """
    # 先解码校验，成功后才把原始文件落盘——避免"不可解码/可疑内容"被写入
    # static/uploads（filename 由调用方经 upload_guard 生成，扩展名可信）。
    q_raw = _read_image_bgr(image_bytes)
    if q_raw is None:
        return {"ok": False, "message": "图片读取失败，请更换图片重试"}

    upload_path = os.path.join(upload_dir, filename)
    with open(upload_path, "wb") as f:
        f.write(image_bytes)

    plate_crop = {
        "detected": False,
        "applied": False,
        "confidence": None,
        "method": None,
        "needs_review": False,
        "review_reasons": [],
    }
    detection_image = q_raw
    plate_geometry = None
    is_large_image = should_slice_image(q_raw.shape[1], q_raw.shape[0])
    if ENABLE_PLATE_CROP and is_large_image:
        try:
            cropped_image, crop_detection = crop_plate(q_raw)
            crop_confidence = float(crop_detection.confidence)
            crop_reasons = list(crop_detection.review_reasons)
            apply_crop = (
                crop_confidence >= 0.80
                and "little_background_removed" not in crop_reasons
            )
            if apply_crop:
                detection_image = cropped_image
            # 即使未裁剪，也用检测到的培养皿几何过滤切片，避免背景块参与选块
            origin_x = crop_detection.x1 if apply_crop else 0
            origin_y = crop_detection.y1 if apply_crop else 0
            plate_geometry = {
                "cx": crop_detection.cx - origin_x,
                "cy": crop_detection.cy - origin_y,
                "radius": crop_detection.radius,
            }
            plate_crop.update({
                "detected": True,
                "applied": apply_crop,
                "confidence": round(crop_confidence, 6),
                "method": crop_detection.method,
                "needs_review": crop_detection.needs_review,
                "review_reasons": crop_reasons,
                "bbox": [
                    crop_detection.x1,
                    crop_detection.y1,
                    crop_detection.x2,
                    crop_detection.y2,
                ],
                "output_size": [
                    int(detection_image.shape[1]),
                    int(detection_image.shape[0]),
                ],
            })
        except (ValueError, cv2.error) as exc:
            plate_crop["reason"] = str(exc)

    # ---- 训练域归一化锚点：切片前把短边统一缩放到 1200 ----
    # 用户上传分辨率不定（1200x1600 / 3072x4096 / ...），直接按固定 448 像素
    # 窗口切片会因分辨率不同而取到不同的皿面物理范围，导致训练/推理漂移。
    # 这里与训练端共用 tile_selection.normalize_plate_image，取景范围恒定。
    normalize_applied = bool(ENABLE_TRAINING_DOMAIN_NORMALIZE and is_large_image)
    normalize_scale_value = 1.0
    if normalize_applied:
        detection_image, normalize_scale_value = normalize_plate_image(detection_image)
        if plate_geometry:
            plate_geometry = {
                "cx": plate_geometry["cx"] * normalize_scale_value,
                "cy": plate_geometry["cy"] * normalize_scale_value,
                "radius": plate_geometry["radius"] * normalize_scale_value,
            }
    plate_crop.update({
        "normalize_applied": normalize_applied,
        "normalize_scale": round(normalize_scale_value, 6),
        "normalized_size": [
            int(detection_image.shape[1]),
            int(detection_image.shape[0]),
        ],
    })

    whole_plate_image = detection_image
    detection_image, _, selected_classification, image_selection = (
        _select_detection_image(
            detection_image,
            upload_path,
            plate_geometry=plate_geometry,
            force_slice=is_large_image,
        )
    )
    classification = selected_classification
    if classification is None:
        # 非切片路径（小图/特写）或切片无候选块：统一还原训练域视图后整图分类，
        # 与训练端整皿视图/特写样本（tile_selection.training_view）同分布。
        classifications = classify_images([training_view(detection_image)])
        classification = classifications[0] if classifications else None
    if not classification or not classification.get("top3"):
        return {"ok": False, "message": "HwishAI未返回菌种候选"}

    # 整皿图分类：还原训练域视图（中心75%方窗 -> 短边1200），
    # 实测原始皿 Top1 6% -> 33%，远超原生分辨率整皿与 448 切片路径
    whole_plate_classification = None
    if is_large_image:
        try:
            plate_view = training_view(whole_plate_image)
            wp_results = classify_images([plate_view])
            whole_plate_classification = wp_results[0] if wp_results else None
        except Exception:
            whole_plate_classification = None

    low_confidence = False
    if whole_plate_classification and whole_plate_classification.get("top3"):
        wp_conf = whole_plate_classification["top3"][0]["confidence"]
        wp_risk = (whole_plate_classification.get("input_risk") or {}).get("level")
        tile_risk = (classification.get("input_risk") or {}).get("level")
        tile_conf = classification["top3"][0]["confidence"]
        # 整皿训练域视图是单路径中最准的（实测 33% > 切片 12%），
        # 只要它置信度不算太低就优先采用；仅在其极弱时回退到置信度更高的路径
        if wp_conf >= 0.15 or wp_conf >= tile_conf or tile_conf < 0.4:
            classification = whole_plate_classification
            # ---- 门禁已注释（演示模式）：不再对整皿视角做风险降级 ----
    if classification["top3"][0]["confidence"] < 0.4:
        low_confidence = True

    result_filename = (
        f"{os.path.splitext(filename)[0]}_classified.jpg"
    )
    result_path = os.path.join(result_dir, result_filename)
    if not cv2.imwrite(result_path, detection_image):
        return {"ok": False, "message": "识别结果图片保存失败"}

    raw_image_confidence = float(classification.get("confidence", 0.0))
    # ---- 门禁已注释（演示模式）：缺失 input_risk 时也给无害默认值 ----
    input_risk = classification.get("input_risk") or {
        "level": "low",
        "label": "未启用",
        "score": 0.0,
        "soft_only": True,
        "temporary_gate": False,
        "message": "门禁已关闭（演示模式），Top3 直接来自封闭分类器与 XGBoost 打分。",
        "reasons": [],
        "signals": {},
    }
    image_selection["confidence"] = round(raw_image_confidence, 6)
    image_selection["risk_level"] = input_risk.get("level", "medium")

    strain_candidates = _strain_match_candidates()
    strain_by_scientific_name = {
        " ".join(candidate.get("scientific_name", "").split()).casefold(): candidate
        for candidate in strain_candidates
        if candidate.get("scientific_name")
    }
    classifier_aliases = {
        "Faucicola osloensis": "Moraxella osloensis",
        "Staphylococcus ureilyticu": "Staphylococcus ureilyticus",
    }
    knowledge_lookup_names = [
        classifier_aliases.get(item.get("species_name", ""), item.get("species_name", ""))
        for item in classification["top3"]
        if item.get("species_name")
    ]
    knowledge_by_scientific_name = {}
    if knowledge_lookup_names:
        knowledge_records = (
            db.session.query(BacdiveRecord.id, BacdiveRecord.species_name)
            .filter(BacdiveRecord.species_name.in_(knowledge_lookup_names))
            .order_by(BacdiveRecord.bacdive_id)
            .all()
        )
        for record_id, species_name in knowledge_records:
            normalized_name = " ".join((species_name or "").split()).casefold()
            knowledge_by_scientific_name.setdefault(normalized_name, record_id)

    top_candidates = []
    for rank, item in enumerate(classification["top3"], start=1):
        scientific_name = item.get("species_name", "")
        lookup_name = classifier_aliases.get(scientific_name, scientific_name)
        normalized_lookup_name = " ".join(lookup_name.split()).casefold()
        strain = strain_by_scientific_name.get(normalized_lookup_name)
        knowledge_record_id = (
            strain.get("knowledge_record_id") if strain else None
        ) or knowledge_by_scientific_name.get(normalized_lookup_name)
        classifier_confidence = float(item.get("confidence", 0.0))
        classifier_chinese_name = item.get("chinese_name", "")
        top_candidates.append({
            "rank": rank,
            "matched_strain_id": strain.get("strain_id") if strain else None,
            "matched_strain_name": (
                strain.get("strain_name")
                if strain
                else classifier_chinese_name or scientific_name
            ),
            "classifier_species_name": scientific_name,
            "classifier_chinese_name": classifier_chinese_name,
            "classifier_confidence": classifier_confidence,
            "effective_confidence": classifier_confidence,
            "match_score": classifier_confidence,
            "image_score": classifier_confidence,
            "low_confidence": classifier_confidence < 0.5,
            "input_risk_level": input_risk.get("level", "medium"),
            "recognition_model": f"HwishAI {HWISHAI_CLASSIFIER_MODEL}",
            "knowledge_record_id": knowledge_record_id,
            "knowledge_url": (
                url_builder(knowledge_record_id)
                if (url_builder and knowledge_record_id)
                else None
            ),
        })

    return {
        "ok": True,
        "message": "HwishAI菌种识别完成（BioCLIP + XGBoost）",
        "top_candidates": top_candidates,
        "top_detection": top_candidates[0],
        "result_path": result_path,
        "result_filename": result_filename,
        "detection_image": detection_image,
        "plate_crop": plate_crop,
        "image_selection": image_selection,
        "input_risk": input_risk,
        "low_confidence": low_confidence,
        "upload_path": upload_path,
    }
