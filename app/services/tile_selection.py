"""训练/推理共用的培养皿切片选块模块（仅依赖 cv2 + numpy，零 Flask 依赖）。

从 app/services/recognition.py 抽出的"训练域对齐 + 选块评分"核心逻辑，
线上识别与服务器端训练共用同一份实现，保证训练/推理同分布：

- normalize_plate_image: 分辨率归一化锚点（短边 -> NORMALIZE_SHORT_SIDE），
  消除用户上传分辨率不一（1200x1600 / 3072x4096 / ...）带来的取景漂移；
- training_view: 整皿/特写训练域视图（中心 75% 方窗 -> 短边 1200）；
- select_plate_tiles: 两阶段滑窗 + 内容评分，选出 SLICE_SIZE 候选窗口。

服务器端训练复用方式：把本文件单独拷贝到训练项目（依赖只有 cv2/numpy），
数据集构建脚本调用 normalize_plate_image -> select_plate_tiles 落盘训练切片，
整皿/特写样本调用 training_view。修改选块参数时只改本文件，两端同步生效。
"""
import cv2
import numpy as np

# ---- 训练域对齐常量 ----
NORMALIZE_SHORT_SIDE = 1200  # 切片前统一把短边缩放到该尺寸（放大/缩小均可）
TRAINING_VIEW_SIZE = 1200    # 整皿/特写训练域视图：中心75%方窗后短边缩放到该尺寸

# ---- 切片与选块常量 ----
SLICE_TRIGGER_SHORT_SIDE = 1200
SLICE_TRIGGER_LONG_SIDE = 1600
SLICE_SIZE = 448
SLICE_CANDIDATE_COUNT = 8  # 两阶段选块：仅对内容分最高的少量切片分类，再做概率加权聚合
SLICE_MIN_STD = 8.0
SLICE_MIN_EDGE_RATIO = 0.001
SLICE_MIN_PLATE_COVERAGE = 0.985
# 选块优先档：菌落数 <= 该值的切片计满分并优先作为展示块（菌少、可读性好）。
# 改这里即可调整"优先取多少菌以内的图"；全皿没有此类块时自动退回最优块。
SLICE_PREFERRED_MAX_COLONIES = 15
SLICE_SCORE_SIZE = 192
SLICE_MAX_FOREGROUND_RATIO = 0.42
SLICE_MAX_LARGEST_COMPONENT_RATIO = 0.40


def resize_short(image, size):
    """短边缩放到指定尺寸，保持宽高比；缩小用 INTER_AREA，放大用 INTER_CUBIC。"""
    h, w = image.shape[:2]
    scale = float(size) / float(min(h, w))
    interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
    return cv2.resize(
        image,
        (int(round(w * scale)), int(round(h * scale))),
        interpolation=interpolation,
    )


def normalize_plate_image(image):
    """皿图短边统一缩放到 NORMALIZE_SHORT_SIDE，返回 (新图, 缩放系数)。

    所有分辨率不一的皿图在切片前都必须经过这里，保证 SLICE_SIZE 取景窗口
    覆盖的皿面物理比例恒定，训练/推理同分布。缩放系数用于同步缩放
    plate_geometry 等以原图为基准的图像坐标。
    """
    h, w = image.shape[:2]
    scale = float(NORMALIZE_SHORT_SIDE) / float(min(h, w))
    return resize_short(image, NORMALIZE_SHORT_SIDE), scale


def training_view(image):
    """整皿/特写训练域视图：中心 75% 方窗 + 短边缩放到 TRAINING_VIEW_SIZE。

    该变换对输入分辨率尺度不变（先裁后缩与先缩后裁结果一致）。线上整皿覆盖
    路径与训练端整皿视图/特写样本都调用本函数，保证同分布。
    """
    h, w = image.shape[:2]
    q = int(min(h, w) * 0.75)
    x1 = (w - q) // 2
    y1 = (h - q) // 2
    return resize_short(image[y1:y1 + q, x1:x1 + q], TRAINING_VIEW_SIZE)


def should_slice_image(width, height):
    short_side, long_side = sorted((int(width), int(height)))
    return (
        short_side > SLICE_TRIGGER_SHORT_SIDE
        and long_side > SLICE_TRIGGER_LONG_SIDE
    )


def _tile_positions(length, tile_size, stride):
    if length <= tile_size:
        return [0]
    positions = list(range(0, length - tile_size + 1, stride))
    last_position = length - tile_size
    if positions[-1] != last_position:
        positions.append(last_position)
    return positions


def _plate_coverage_mask(x, y, tile_size, plate_geometry):
    if not plate_geometry:
        return None, 1.0
    yy, xx = np.ogrid[y:y + tile_size, x:x + tile_size]
    radius = float(plate_geometry["radius"]) * 0.94
    mask = (
        (xx - float(plate_geometry["cx"])) ** 2
        + (yy - float(plate_geometry["cy"])) ** 2
        <= radius ** 2
    )
    return mask, float(mask.mean())


def tile_content_score(tile, plate_mask=None):
    """评估切片中的独立菌落质量；严重粘连或划线区域直接淘汰。

    使用局部 Lab 色差生成前景，距离变换峰判断一个连通域内包含几个菌落中心，
    再结合圆度、凸度、间距和边界清晰度评分。返回的 colony_count 仅统计
    轮廓清楚的独立单峰菌落，不再把粘连菌团当作一个优质菌落。
    """
    height, width = tile.shape[:2]
    scale = min(1.0, SLICE_SCORE_SIZE / float(max(height, width)))
    if scale < 1.0:
        analysis_size = (
            max(1, int(round(width * scale))),
            max(1, int(round(height * scale))),
        )
        tile = cv2.resize(tile, analysis_size, interpolation=cv2.INTER_AREA)
        if plate_mask is not None:
            plate_mask = cv2.resize(
                plate_mask.astype(np.uint8),
                analysis_size,
                interpolation=cv2.INTER_NEAREST,
            ).astype(bool)

    gray = cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY)
    gray_std = float(gray.std())
    edges = cv2.Canny(gray, 50, 150)
    edge_ratio = float((edges > 0).mean())
    if gray_std < SLICE_MIN_STD or edge_ratio < SLICE_MIN_EDGE_RATIO:
        return None

    valid_mask = (
        plate_mask.astype(bool)
        if plate_mask is not None
        else np.ones(gray.shape, dtype=bool)
    )
    valid_area = max(int(valid_mask.sum()), 1)

    # 使用局部背景而非固定灰度阈值，同时覆盖亮菌落、暗菌落和有色菌落。
    lab = cv2.cvtColor(tile, cv2.COLOR_BGR2LAB).astype(np.float32)
    background_window = max(31, int(round(max(gray.shape) * 0.24)) | 1)
    local_background = cv2.blur(
        lab,
        (background_window, background_window),
    )
    local_color_delta = np.linalg.norm(lab - local_background, axis=2)
    local_gray_background = cv2.blur(
        gray,
        (background_window, background_window),
    ).astype(np.float32)
    local_gray_delta = np.abs(gray.astype(np.float32) - local_gray_background)

    # 培养基通常占切片多数，以中位色作为主背景可把有纹理的大菌落连成完整区域。
    background_color = np.median(lab[valid_mask], axis=0)
    global_color_delta = np.linalg.norm(lab - background_color, axis=2)
    background_gray = float(np.median(gray[valid_mask]))
    global_gray_delta = np.abs(gray.astype(np.float32) - background_gray)
    detail = (
        0.55 * global_color_delta
        + 0.20 * global_gray_delta
        + 0.20 * local_color_delta
        + 0.05 * local_gray_delta
    )

    valid_detail = detail[valid_mask]
    robust_high = float(np.percentile(valid_detail, 99))
    if robust_high < 4.0:
        return None
    scaled_detail = np.clip(detail * (255.0 / robust_high), 0, 255).astype(np.uint8)
    valid_scaled = scaled_detail[valid_mask].reshape(-1, 1)
    threshold, _ = cv2.threshold(
        valid_scaled,
        0,
        255,
        cv2.THRESH_BINARY + cv2.THRESH_OTSU,
    )
    colony_mask = (
        (scaled_detail > threshold)
        & (detail >= 4.0)
        & valid_mask
    ).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    colony_mask = cv2.morphologyEx(colony_mask, cv2.MORPH_CLOSE, kernel)
    colony_mask = cv2.morphologyEx(colony_mask, cv2.MORPH_OPEN, kernel)
    colony_mask[~valid_mask] = 0

    foreground_area = int(colony_mask.sum())
    foreground_ratio = foreground_area / float(valid_area)
    if foreground_ratio <= 0.0005 or foreground_ratio > SLICE_MAX_FOREGROUND_RATIO:
        return None

    component_count, labels, stats, centroids = cv2.connectedComponentsWithStats(
        colony_mask,
        8,
    )
    gradient_x = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gradient_y = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    gradient = cv2.magnitude(gradient_x, gradient_y)

    isolated = []
    merged_area = 0
    merged_count = 0
    elongated_area = 0
    boundary_area = 0
    component_area = 0
    largest_component = 0
    for index in range(1, component_count):
        area = int(stats[index, cv2.CC_STAT_AREA])
        if area < 10:
            continue
        component_area += area
        largest_component = max(largest_component, area)
        x = int(stats[index, cv2.CC_STAT_LEFT])
        y = int(stats[index, cv2.CC_STAT_TOP])
        width = int(stats[index, cv2.CC_STAT_WIDTH])
        height = int(stats[index, cv2.CC_STAT_HEIGHT])
        component = (labels[y:y + height, x:x + width] == index).astype(np.uint8)
        contours, _ = cv2.findContours(
            component,
            cv2.RETR_EXTERNAL,
            cv2.CHAIN_APPROX_SIMPLE,
        )
        if not contours:
            continue
        contour = max(contours, key=cv2.contourArea)
        perimeter = float(cv2.arcLength(contour, True))
        circularity = (
            float(4.0 * np.pi * area / (perimeter * perimeter))
            if perimeter > 0
            else 0.0
        )
        hull_area = float(cv2.contourArea(cv2.convexHull(contour)))
        solidity = float(area / hull_area) if hull_area > 0 else 0.0
        aspect_ratio = max(width, height) / max(min(width, height), 1)

        distance = cv2.distanceTransform(component, cv2.DIST_L2, 5)
        max_distance = float(distance.max())
        peak_count = 0
        if max_distance >= 1.5:
            peak_threshold = max(1.5, max_distance * 0.30)
            peak_window = max(5, int(round(max_distance * 0.55)) | 1)
            peak_kernel = cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE,
                (peak_window, peak_window),
            )
            local_maximum = cv2.dilate(distance, peak_kernel)
            peak_regions = (
                (distance >= local_maximum - 1e-3)
                & (distance >= peak_threshold)
            ).astype(np.uint8)
            peak_regions = cv2.dilate(peak_regions, kernel)
            peak_count = max(
                cv2.connectedComponents(peak_regions, connectivity=8)[0] - 1,
                0,
            )

        boundary = cv2.morphologyEx(component, cv2.MORPH_GRADIENT, kernel)
        boundary_values = gradient[y:y + height, x:x + width][boundary > 0]
        clarity = (
            float(np.clip(boundary_values.mean() / 80.0, 0.0, 1.0))
            if boundary_values.size
            else 0.0
        )

        is_elongated = aspect_ratio > 2.4
        touches_boundary = (
            x <= 1
            or y <= 1
            or x + width >= gray.shape[1] - 1
            or y + height >= gray.shape[0] - 1
        )
        max_isolated_area = valid_area * 0.35
        is_large_textured_colony = (
            area >= valid_area * 0.03
            and circularity >= 0.20
            and solidity >= 0.85
        )
        has_clear_shape = circularity >= 0.52 or is_large_textured_colony
        is_merged = (
            peak_count >= 2
            or area > max_isolated_area
            or circularity < 0.20
            or solidity < 0.72
            or is_elongated
            or touches_boundary
        )
        is_isolated = (
            12 <= area <= max_isolated_area
            and peak_count == 1
            and has_clear_shape
            and solidity >= 0.78
            and aspect_ratio <= 1.9
            and max_distance >= 1.5
            and not touches_boundary
        )
        if is_merged:
            merged_count += 1
            merged_area += area
        if is_elongated:
            elongated_area += area
        if touches_boundary:
            boundary_area += area
        if is_isolated:
            isolated.append({
                "area": area,
                "center": np.asarray(centroids[index], dtype=np.float32),
                "radius": float(np.sqrt(area / np.pi)),
                "circularity": min(circularity, 1.0),
                "solidity": min(solidity, 1.0),
                "clarity": clarity,
            })

    colony_count = len(isolated)
    if colony_count == 0 or component_area == 0:
        return None

    largest_component_ratio = largest_component / float(valid_area)
    merged_fraction = merged_area / float(component_area)
    if (
        largest_component_ratio > SLICE_MAX_LARGEST_COMPONENT_RATIO
        or (merged_fraction > 0.78 and colony_count < 3)
    ):
        return None

    areas = np.asarray([item["area"] for item in isolated], dtype=np.float32)
    centers = np.asarray([item["center"] for item in isolated], dtype=np.float32)
    radii = np.asarray([item["radius"] for item in isolated], dtype=np.float32)
    if colony_count >= 2:
        distances = np.linalg.norm(
            centers[:, None, :] - centers[None, :, :],
            axis=2,
        )
        np.fill_diagonal(distances, np.inf)
        radius_sums = radii[:, None] + radii[None, :]
        normalized_gaps = (distances - radius_sums) / np.maximum(radius_sums, 1.0)
        nearest_gaps = normalized_gaps.min(axis=1)
        separation_score = float(
            np.clip(np.median(nearest_gaps) / 1.25, 0.0, 1.0)
        )
    else:
        # 单个菌落可以保留，但不会再获得满分孤立度。
        separation_score = 0.35

    if colony_count < 3:
        count_score = colony_count / 3.0
    elif colony_count <= SLICE_PREFERRED_MAX_COLONIES:
        count_score = 1.0
    else:
        count_score = float(
            np.exp(-(colony_count - SLICE_PREFERRED_MAX_COLONIES) / 10.0)
        )
    isolated_fraction = float(areas.sum() / max(component_area, 1))
    shape_score = float(np.mean([
        0.55 * item["circularity"] + 0.45 * item["solidity"]
        for item in isolated
    ]))
    clarity_score = float(np.mean([item["clarity"] for item in isolated]))
    size_cv = float(areas.std() / max(areas.mean(), 1.0)) if colony_count >= 2 else 0.5
    size_consistency = float(np.clip(1.0 - size_cv, 0.0, 1.0))
    density_penalty = float(
        np.clip((foreground_ratio - 0.18) / 0.24, 0.0, 1.0)
    )
    elongated_fraction = elongated_area / float(component_area)
    boundary_fraction = boundary_area / float(component_area)
    if boundary_fraction > 0.80:
        return None
    score = (
        0.30 * isolated_fraction
        + 0.20 * separation_score
        + 0.15 * shape_score
        + 0.15 * clarity_score
        + 0.10 * count_score
        + 0.10 * size_consistency
        - 0.35 * merged_fraction
        - 0.25 * density_penalty
        - 0.20 * elongated_fraction
        - 0.15 * boundary_fraction
    )
    score = max(0.0, float(score))
    if score < 0.05:
        return None
    return {
        "score": score,
        "colony_count": colony_count,
        "merged_component_count": merged_count,
        "foreground_ratio": foreground_ratio,
        "merged_fraction": merged_fraction,
        "boundary_fraction": boundary_fraction,
        "separation_score": separation_score,
        "shape_score": shape_score,
        "clarity_score": clarity_score,
    }


def select_plate_tiles(
    image,
    plate_geometry=None,
    force_slice=False,
    candidate_count=SLICE_CANDIDATE_COUNT,
):
    """在皿图上选出内容分最高的若干 SLICE_SIZE 窗口（纯 CV 评分，不含分类）。

    训练与推理共用：
    - 训练：normalize_plate_image 后调用本函数，取前 K 个窗口落盘为训练切片；
    - 推理：normalize_plate_image 后调用本函数，取候选窗口再交给分类器分类聚合。

    返回 (detection_image, candidates, selection)：
    - candidates: 按 content_score 降序的窗口列表，每项含 image(BGR) 与评分元数据
      （content_score/colony_count/merged_component_count/foreground_ratio/
      merged_fraction/boundary_fraction/separation_score/shape_score/
      clarity_score/plate_coverage/name）；
    - selection: 选块过程元数据（applied/tile_size/total_tiles/eligible_tiles/
      sampled_tiles/refinement_applied/original_size）。
    """
    height, width = image.shape[:2]
    selection = {
        "applied": False,
        "original_size": [int(width), int(height)],
        "tile_size": None,
        "total_tiles": 0,
        "sampled_tiles": 1,
        "selected_tile": None,
        "confidence": None,
    }
    if not force_slice and not should_slice_image(width, height):
        return image, [], selection

    ranked_tiles = []
    scored_positions = set()

    def score_positions(x_positions, y_positions):
        for y in y_positions:
            for x in x_positions:
                position = (x, y)
                if position in scored_positions:
                    continue
                scored_positions.add(position)
                tile = image[y:y + SLICE_SIZE, x:x + SLICE_SIZE]
                plate_mask, plate_coverage = _plate_coverage_mask(
                    x,
                    y,
                    SLICE_SIZE,
                    plate_geometry,
                )
                if plate_coverage < SLICE_MIN_PLATE_COVERAGE:
                    continue
                scored = tile_content_score(tile, plate_mask)
                if scored is None:
                    continue
                ranked_tiles.append({
                    "image": tile,
                    "content_score": scored["score"],
                    "colony_count": scored["colony_count"],
                    "merged_component_count": scored["merged_component_count"],
                    "foreground_ratio": scored["foreground_ratio"],
                    "merged_fraction": scored["merged_fraction"],
                    "boundary_fraction": scored["boundary_fraction"],
                    "separation_score": scored["separation_score"],
                    "shape_score": scored["shape_score"],
                    "clarity_score": scored["clarity_score"],
                    "plate_coverage": plate_coverage,
                    "name": f"tile_x{x:04d}_y{y:04d}",
                })

    coarse_stride = int(SLICE_SIZE * 0.8)
    score_positions(
        _tile_positions(width, SLICE_SIZE, coarse_stride),
        _tile_positions(height, SLICE_SIZE, coarse_stride),
    )
    preliminary_best = max(
        ranked_tiles,
        key=lambda item: item["content_score"],
        default=None,
    )
    needs_refinement = (
        preliminary_best is None
        or preliminary_best["content_score"] < 0.45
        or preliminary_best["merged_fraction"] > 0.45
        or preliminary_best["boundary_fraction"] > 0.35
    )
    if needs_refinement:
        refinement_stride = SLICE_SIZE // 2
        score_positions(
            _tile_positions(width, SLICE_SIZE, refinement_stride),
            _tile_positions(height, SLICE_SIZE, refinement_stride),
        )

    if not ranked_tiles:
        return image, [], selection

    ranked_tiles.sort(key=lambda item: item["content_score"], reverse=True)
    candidates = ranked_tiles[:candidate_count]
    selection.update({
        "applied": True,
        "tile_size": [SLICE_SIZE, SLICE_SIZE],
        "total_tiles": len(scored_positions),
        "eligible_tiles": len(ranked_tiles),
        "sampled_tiles": len(candidates),
        "refinement_applied": needs_refinement,
    })
    return image, candidates, selection
