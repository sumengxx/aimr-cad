# -*- coding: utf-8 -*-
"""国标查表数据（阶段 4 校验引擎的唯一权威数据层）。

数据来源与核对状态（2026-10-19）：
- GB/T 5277-1985《紧固件 螺栓和螺钉通孔》：精/中/粗三档，逐行核对。
- GB/T 6403.4-2008《零件倒圆与倒角》：表 1 尺寸系列（0.1~8.0 mm）与 5.1~5.4 关系。
- GB/T 1800.2-2020 表 1：标准公差 IT01~IT18，公称尺寸至 3150 mm。
  原表 IT01~IT11 单位为 μm、IT12~IT18 单位为 mm；本模块统一换算成 μm。
- GB/T 196：这里只存公称直径，用于识别螺纹规格；完整螺纹尺寸表未入库。

注意：完整孔/轴极限偏差表（GB/T 1800.1 表 2~32）尚未取得可信数据。
可计算范围（Wave 1 扩充）：
- H/h/JS/js：由 IT 值直接计算（GB/T 1800.2 表 1）；
- K/M/N 孔（IT3~IT8）：ES = 基本偏差(K=-2, M=-4, N=-8 μm) + Δ，Δ = ITn − IT(n−1)
  （GB/T 1800.1-2020 基本偏差计算规则）。锚点核对：Ø25 K7 = +0.006/−0.015、
  Ø50 K7 = +0.007/−0.018、Ø10 K7 = +0.004/−0.011、Ø25 N7 = 0/−0.021、
  Ø25 M7 = +0.004/−0.017（教材常见值；待 GB/T 1800.1 原文照片复核，
  见 tools/crosscheck_tolerance.py）。
其余字母（P~ZC、轴 k~zc 等）一律由上层标记为“数据未入库”，不得臆造数值。
"""

import re

# GB/T 5277-1985 螺栓和螺钉通孔：螺纹规格 → (精装配, 中等装配, 粗装配) mm
GB5277_CLEARANCE = {
    "M1":   (1.1, 1.2, 1.3),
    "M1.2": (1.3, 1.4, 1.5),
    "M1.4": (1.5, 1.6, 1.8),
    "M1.6": (1.7, 2.0, 2.2),
    "M1.8": (2.0, 2.1, 2.4),
    "M2":   (2.2, 2.4, 2.6),
    "M2.5": (2.7, 2.9, 3.1),
    "M3":   (3.2, 3.4, 3.6),
    "M3.5": (3.7, 3.9, 4.2),
    "M4":   (4.3, 4.5, 4.8),
    "M4.5": (4.8, 5.0, 5.3),
    "M5":   (5.3, 5.5, 5.8),
    "M6":   (6.4, 6.6, 7.0),
    "M7":   (7.4, 7.6, 8.0),
    "M8":   (8.4, 9.0, 10.0),
    "M10":  (10.5, 11.0, 12.0),
    "M12":  (13.0, 13.5, 14.5),
    "M14":  (15.0, 15.5, 16.5),
    "M16":  (17.0, 17.5, 18.5),
    "M18":  (19.0, 20.0, 21.0),
    "M20":  (21.0, 22.0, 24.0),
    "M22":  (23.0, 24.0, 26.0),
    "M24":  (25.0, 26.0, 28.0),
}

FIT_INDEX = {"fine": 0, "medium": 1, "coarse": 2}
FIT_NAMES = {"fine": "精装配", "medium": "中等装配", "coarse": "粗装配"}

# 兼容旧接口：只返回中等装配
GB5277_MEDIUM_CLEARANCE = {k: v[1] for k, v in GB5277_CLEARANCE.items()}

# GB/T 6403.4-2008 表 1 倒圆/倒角尺寸系列值 (mm)
GB6403_4_RADII = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.2, 1.6,
                  2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0)
GB6403_4_FILLET_R = list(GB6403_4_RADII)   # 兼容旧名

# GB/T 6403.4-2008 5.1~5.4 装配关系（文字描述，供阶段 5 倒角特征使用）
GB6403_4_RULES = {
    "5.1": "内角倒圆、外角倒角时，C1 > R",
    "5.2": "内角倒圆、外角倒圆时，R1 > R",
    "5.3": "内角倒角、外角倒圆时，C < 0.58 R1",
    "5.4": "内角倒角、外角倒角时，C1 > C",
}

# GB/T 196 普通螺纹公称直径（仅用于识别规格）
GB196_NOMINAL = {
    "M1": 1.0, "M1.2": 1.2, "M1.4": 1.4, "M1.6": 1.6, "M1.8": 1.8,
    "M2": 2.0, "M2.5": 2.5, "M3": 3.0, "M3.5": 3.5, "M4": 4.0,
    "M4.5": 4.5, "M5": 5.0, "M6": 6.0, "M7": 7.0, "M8": 8.0,
    "M10": 10.0, "M12": 12.0, "M14": 14.0, "M16": 16.0, "M18": 18.0,
    "M20": 20.0, "M22": 22.0, "M24": 24.0,
}

# GB/T 196-2003 表 1 粗牙螺距 P（mm）。2026-10-20 按标准录入，待原文照片复核。
# 用途：`op:hole, type:threaded` 按底孔直径 d - P 建模；不是完整螺纹尺寸表。
GB196_COARSE_PITCH = {
    "M1": 0.25, "M1.2": 0.25, "M1.4": 0.3, "M1.6": 0.35, "M1.8": 0.35,
    "M2": 0.4, "M2.5": 0.45, "M3": 0.5, "M3.5": 0.6, "M4": 0.7,
    "M4.5": 0.75, "M5": 0.8, "M6": 1.0, "M7": 1.0, "M8": 1.25,
    "M10": 1.5, "M12": 1.75, "M14": 2.0, "M16": 2.0, "M18": 2.5,
    "M20": 2.5, "M22": 2.5, "M24": 3.0,
}

# GB/T 1800.2-2020 表 1：标准公差数值（统一为 μm）
# 每行：(大于 mm, 至 mm, [IT01, IT0, IT1, ..., IT18])
_IT = [
    (0, 3,       [0.3, 0.5, 0.8, 1.2, 2, 3, 4, 6, 10, 14, 25, 40, 60, 100, 140, 250, 400, 600, 1000, 1400]),
    (3, 6,       [0.4, 0.6, 1, 1.5, 2.5, 4, 5, 8, 12, 18, 30, 48, 75, 120, 180, 300, 480, 750, 1200, 1800]),
    (6, 10,      [0.4, 0.6, 1, 1.5, 2.5, 4, 6, 9, 15, 22, 36, 58, 90, 150, 220, 360, 580, 900, 1500, 2200]),
    (10, 18,     [0.5, 0.8, 1.2, 2, 3, 5, 8, 11, 18, 27, 43, 70, 110, 180, 270, 430, 700, 1100, 1800, 2700]),
    (18, 30,     [0.6, 1.0, 1.5, 2.5, 4, 6, 9, 13, 21, 33, 52, 84, 130, 210, 330, 520, 840, 1300, 2100, 3300]),
    (30, 50,     [0.6, 1.0, 1.5, 2.5, 4, 7, 11, 16, 25, 39, 62, 100, 160, 250, 390, 620, 1000, 1600, 2500, 3900]),
    (50, 80,     [0.8, 1.2, 2, 3, 5, 8, 13, 19, 30, 46, 74, 120, 190, 300, 460, 740, 1200, 1900, 3000, 4600]),
    (80, 120,    [1.0, 1.5, 2.5, 4, 6, 10, 15, 22, 35, 54, 87, 140, 220, 350, 540, 870, 1400, 2200, 3500, 5400]),
    (120, 180,   [1.2, 2, 3.5, 5, 8, 12, 18, 25, 40, 63, 100, 160, 250, 400, 630, 1000, 1600, 2500, 4000, 6300]),
    (180, 250,   [2, 3, 4.5, 7, 10, 14, 20, 29, 46, 72, 115, 185, 290, 460, 720, 1150, 1850, 2900, 4600, 7200]),
    (250, 315,   [2.5, 4, 6, 8, 12, 16, 23, 32, 52, 81, 130, 210, 320, 520, 810, 1300, 2100, 3200, 5200, 8100]),
    (315, 400,   [3, 5, 7, 9, 13, 18, 25, 36, 57, 89, 140, 230, 360, 570, 890, 1400, 2300, 3600, 5700, 8900]),
    (400, 500,   [4, 6, 8, 10, 15, 20, 27, 40, 63, 97, 155, 250, 400, 630, 970, 1550, 2500, 4000, 6300, 9700]),
    (500, 630,   [None, None, 9, 11, 16, 22, 32, 44, 70, 110, 175, 280, 440, 700, 1100, 1750, 2800, 4400, 7000, 11000]),
    (630, 800,   [None, None, 10, 13, 18, 25, 36, 50, 80, 125, 200, 320, 500, 800, 1250, 2000, 3200, 5000, 8000, 12500]),
    (800, 1000,  [None, None, 11, 15, 21, 28, 40, 56, 90, 140, 230, 360, 560, 900, 1400, 2300, 3600, 5600, 9000, 14000]),
    (1000, 1250, [None, None, 13, 18, 24, 33, 47, 66, 105, 165, 260, 420, 660, 1050, 1650, 2600, 4200, 6600, 10500, 16500]),
    (1250, 1600, [None, None, 15, 21, 29, 39, 55, 78, 125, 195, 310, 500, 780, 1250, 1950, 3100, 5000, 7800, 12500, 19500]),
    (1600, 2000, [None, None, 18, 25, 35, 46, 65, 92, 150, 230, 370, 600, 920, 1500, 2300, 3700, 6000, 9200, 15000, 23000]),
    (2000, 2500, [None, None, 22, 30, 41, 55, 78, 110, 175, 280, 440, 700, 1100, 1750, 2800, 4400, 7000, 11000, 17500, 28000]),
    (2500, 3150, [None, None, 26, 36, 50, 68, 96, 135, 210, 330, 540, 860, 1350, 2100, 3300, 5400, 8600, 13500, 21000, 33000]),
]

GB1800_2_IT_ROWS = _IT
IT_GRADE_NAMES = ["IT01", "IT0"] + [f"IT{i}" for i in range(1, 19)]

# 支持的、可由 IT 值直接计算的公差带
_COMPUTABLE_BANDS = {"H", "h", "JS", "js"}
# K/M/N 孔基本偏差（μm，Δ 法），仅 IT3~IT8（Wave 1 / A2）
_KMN_BASE_UM = {"K": -2.0, "M": -4.0, "N": -8.0}


def clearance_hole_diameter(spec: str, fit: str = "medium"):
    """按 GB/T 5277 查通孔直径；未知规格/fit 返回 None。"""
    row = GB5277_CLEARANCE.get(str(spec).upper().strip())
    idx = FIT_INDEX.get(str(fit).lower().strip())
    if row is None or idx is None:
        return None
    return row[idx]


_METRIC_THREAD_RE = re.compile(
    r"^M(\d+(?:\.\d+)?)(?:\s*[X×*]\s*(\d+(?:\.\d+)?))?(?:\s*-\s*[A-Z0-9]+)?$"
)


def _normalize_coarse_spec(spec: str) -> str:
    s = str(spec).upper().strip()
    if s in GB5277_CLEARANCE:
        return s
    m = _METRIC_THREAD_RE.fullmatch(s)
    if not m:
        return s
    nom = float(m.group(1))
    base = f"M{nom:g}"
    if base not in GB5277_CLEARANCE:
        return s
    pitch_str = m.group(2)
    if pitch_str is None:
        return base
    coarse_p = GB196_COARSE_PITCH.get(base)
    if coarse_p is not None and abs(float(pitch_str) - coarse_p) < 1e-6:
        return base
    return s


def check_hole_spec(spec: str, fit: str = "medium"):
    """返回 (ok, message, diameter_mm)。"""
    s = _normalize_coarse_spec(spec)
    f = str(fit).lower().strip()
    if s not in GB5277_CLEARANCE:
        return False, f"孔规格 {spec!r} 不在 GB/T 5277 常用表内（GB/T 196 也无此规格）", None
    if f not in FIT_INDEX:
        return False, f"装配形式 {fit!r} 应为 fine/medium/coarse（GB/T 5277）", None
    d = GB5277_CLEARANCE[s][FIT_INDEX[f]]
    return True, f"{s} 通孔 Ø{d:g}（GB/T 5277 {FIT_NAMES[f]}）", d


def is_valid_fillet_radius(r_mm: float) -> bool:
    """圆角半径是否属于 GB/T 6403.4-2008 表 1 系列。"""
    try:
        r = round(float(r_mm), 6)
    except Exception:
        return False
    return any(abs(r - x) < 1e-9 for x in GB6403_4_RADII)


def check_fillet_radius(r_mm: float):
    """返回 (ok, message)。"""
    if is_valid_fillet_radius(r_mm):
        return True, f"R{float(r_mm):g} 符合 GB/T 6403.4 表 1 系列"
    return False, f"R{float(r_mm):g} 不在 GB/T 6403.4 表 1 推荐系列内"


def is_valid_chamfer_size(c_mm: float) -> bool:
    """倒角宽度是否属于 GB/T 6403.4-2008 表 1 系列（与倒圆同一系列）。"""
    try:
        c = round(float(c_mm), 6)
    except Exception:
        return False
    return any(abs(c - x) < 1e-9 for x in GB6403_4_RADII)


def check_chamfer_size(c_mm: float):
    """返回 (ok, message)。"""
    if is_valid_chamfer_size(c_mm):
        return True, f"C{float(c_mm):g} 符合 GB/T 6403.4 表 1 系列"
    return False, f"C{float(c_mm):g} 不在 GB/T 6403.4 表 1 推荐系列内"


def tap_drill_diameter(spec: str):
    """螺纹底孔直径 d − P（支持粗牙查表如 M10/M10-6H 及显式螺距如 M10x1.5/M16x1.5/M25x1.5）。

    返回 (diameter_mm, pitch_mm)；规格不在表内且无显式螺距返回 (None, None)。
    仅用于 `type:threaded` 的几何建模，不代表完整螺纹尺寸。
    """
    s = str(spec).upper().strip()
    p = GB196_COARSE_PITCH.get(s)
    d = GB196_NOMINAL.get(s)
    if d is not None and p is not None:
        return round(d - p, 4), p
    m = _METRIC_THREAD_RE.fullmatch(s)
    if not m:
        return None, None
    nom = float(m.group(1))
    pitch_str = m.group(2)
    if pitch_str is None:
        base = f"M{nom:g}"
        p = GB196_COARSE_PITCH.get(base)
        d = GB196_NOMINAL.get(base)
        if d is not None and p is not None:
            return round(d - p, 4), p
        return None, None
    pitch = float(pitch_str)
    if 1.0 <= nom <= 100.0 and 0.2 <= pitch <= nom * 0.45 and nom - pitch > 0.5:
        return round(nom - pitch, 4), pitch
    return None, None


def size_segment(nominal_mm: float):
    """返回 (low, high)，语义为 low < nominal ≤ high；超出 3150 返回 None。"""
    try:
        n = float(nominal_mm)
    except Exception:
        return None
    for low, high, _ in _IT:
        if (low < n <= high) if low else (0 < n <= high):
            return low, high
    return None


def it_value_um(nominal_mm: float, grade: int):
    """按 GB/T 1800.2 表 1 查 IT 值（μm）。返回 None 表示该尺寸段无规定值。"""
    seg = size_segment(nominal_mm)
    if seg is None:
        return None
    try:
        g = int(grade)
    except Exception:
        return None
    if g < 1 or g > 18:
        return None
    idx = g + 1          # 0=IT01, 1=IT0, 2=IT1
    for low, high, vals in _IT:
        if low == seg[0] and high == seg[1]:
            return vals[idx]
    return None


def parse_band(band: str):
    """解析公差带代号，如 H7 / h6 / JS7 / js6。

    返回 (letter, grade, kind)；无法解析返回 None。
    kind 为 'hole' 或 'shaft'（按字母大小写判断）。
    """
    import re

    m = re.fullmatch(r"\s*([A-Za-z]{1,2})\s*(\d{1,2})\s*", str(band))
    if not m:
        return None
    letters, grade = m.group(1), int(m.group(2))
    if letters == letters.upper():
        kind = "hole"
    elif letters == letters.lower():
        kind = "shaft"
    else:
        return None
    letter = letters.upper() if kind == "hole" else letters.lower()
    if letter.upper() in _KMN_BASE_UM and kind != "hole":
        return None                     # k/m/n 轴的基本偏差未入库
    if letter.upper() not in _COMPUTABLE_BANDS and letter.upper() not in _KMN_BASE_UM:
        return None
    return letter, grade, kind


def limit_deviations_um(nominal_mm: float, band: str):
    """计算 H/h/JS/js 的极限偏差 (lower, upper)，单位 μm。

    返回 (lower, upper) 或 None（该公差带数据未入库/无法计算）。
    等级越界抛 ValueError，由上层转成 fail。
    """
    parsed = parse_band(band)
    if parsed is None:
        return None
    letter, grade, _kind = parsed
    if grade < 1 or grade > 18:
        raise ValueError(f"公差等级 IT{grade} 超出 1~18")
    it = it_value_um(nominal_mm, grade)
    if it is None:
        return None
    if letter == "H":
        return 0.0, float(it)
    if letter == "h":
        return -float(it), 0.0
    if letter in _KMN_BASE_UM:
        # K/M/N 孔（IT3~IT8）：ES = 基本偏差 + Δ，Δ = ITn − IT(n−1)，EI = ES − ITn
        if grade < 3 or grade > 8:
            return None                 # 该范围未入库 → 上层按 not_ingested 处理
        it_n = it_value_um(nominal_mm, grade)
        it_prev = it_value_um(nominal_mm, grade - 1)
        if it_n is None or it_prev is None:
            return None
        delta = float(it_n) - float(it_prev)
        es = _KMN_BASE_UM[letter] + delta
        return es - float(it_n), es
    # JS / js：对称公差带
    half = float(it) / 2.0
    return -half, half
