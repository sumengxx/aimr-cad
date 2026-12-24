# -*- coding: utf-8 -*-
"""图号19阀体2法兰。依据右视图的52/26/40/60/48、R10和R5。

模型坐标X为主轴、Y为右视图水平向右、Z为向上；草图u=-Z,v=Y。
包含独立法兰与按图纸尺寸链建立的诊断指令，未确认项目仍阻止正式验收。
"""
import math
from core.profile_geometry import normalize_path

AXIAL_LENGTH = 71.0
PORT_START = 54.0      # 71-17，底视图右端圆柱段
COLLAR_START = 52.0    # 54-2，底视图凸缘宽2
RIGHT_TAP_START = 55.0 # 71-16，主剖视图右端底孔深16


def flange_profile():
    # Tangent from (Y=0,Z=24) to the R10 ear at (26,0).
    # Its opposite is obtained by symmetry about Z=0, never by sampled pixels.
    d2 = 26**2 + 24**2
    factor = 10 * math.sqrt(d2 - 10**2) / d2
    ty = 26 - 26 * 10**2 / d2 + 24 * factor
    tz = 24 * 10**2 / d2 + 26 * factor
    yz = {"type": "path", "start": [-26, 30], "segments": [
        {"type": "line", "to": [-5, 30]},
        {"type": "arc", "center": [-5, 25], "to": [0, 25], "clockwise": True},
        {"type": "line", "to": [0, 24]},
        {"type": "line", "to": [ty, tz]},
        {"type": "arc", "center": [26, 0], "to": [ty, -tz], "clockwise": True},
        {"type": "line", "to": [0, -24]},
        {"type": "line", "to": [0, -25]},
        {"type": "arc", "center": [-5, -25], "to": [-5, -30], "clockwise": True},
        {"type": "line", "to": [-26, -30]},
        {"type": "arc", "center": [-26, -20], "to": [-36, -20], "clockwise": True},
        {"type": "line", "to": [-36, 20]},
        {"type": "arc", "center": [-26, 20], "to": [-26, 30], "clockwise": True},
    ], "tangent_joins": [0, 1, 3, 4, 6, 7, 8, 9, 10, 11]}
    uv = lambda p: [-p[1], p[0]]
    return normalize_path({**yz, "start": uv(yz["start"]), "segments": [
        {**s, "to": uv(s["to"]), **({"center": uv(s["center"])} if "center" in s else {})}
        for s in yz["segments"]]})


def flange_feature(start_mm=8.0, depth_mm=6.0):
    return {"id": "F1", "op": "extrude", "plane": "right", "start_offset": start_mm,
            "depth": depth_mm, "merge": True, "profile": flange_profile()}


def flange_hole_positions():
    """Physical (Y,Z), matching right-plane hole API and drawing hole spacing."""
    return [[-26.0, 20.0], [-26.0, -20.0], [26.0, 0.0]]


def review_reasons():
    return ["上下两个M20接口、内腔阶梯、Φ37/Φ33主体截面及指定圆角尚未逐项完成实机验收；法兰和轴向总长已按图校正"]


def port_root_profile(radius=2.0):
    """R2 fillet tangent to flange X14 and the unchanged port circle (28,0), R14.

    X12 is internal overlap within the existing flange, not a flange-thickness change.
    The extrusion's Z extent is a separate inferred assumption, never drawing acceptance.
    """
    r = float(radius)
    sx = 14 + r
    a = math.sqrt((14 + r)**2 - (28 - sx)**2)
    px = 28 + 14 * (sx - 28) / (14 + r)
    py = 14 * a / (14 + r)
    return normalize_path({"type":"path", "start":[14,a], "segments":[
        {"type":"arc","center":[sx,a],"to":[px,py],"clockwise":False},
        {"type":"arc","center":[28,0],"to":[px,-py],"clockwise":True},
        {"type":"arc","center":[sx,-a],"to":[14,-a],"clockwise":False},
        {"type":"line","to":[14-r,-a]},
        {"type":"line","to":[14-r,a]},
        {"type":"line","to":[14,a]},
    ],"tangent_joins":[0,1]})


def diagnostic_instruction():
    """Drawing dimensions, with unresolved transitions explicitly retained for review."""
    features = [{**flange_feature(), "merge": False}]
    features.extend([
        {"id": "R1", "op": "revolve", "plane": "front", "after": ["F1"],
         "profile": {"type": "polygon", "points": [[0,0],[10,0],[10,19],[2,19],[0,17]]},
         "axis": "x", "angle": 360, "merge": True},
        {"id": "R2", "op": "revolve", "plane": "front", "after": ["R1"],
         "profile": {"type": "polygon", "points": [
             [14,0],[71,0],[71,12],[69,14],[54,14],[52,16.5],[14,18.5]]},
         "axis": "x", "angle": 360, "merge": True},
        {"id": "F_ROOT", "op": "extrude", "plane": "front", "after": ["R2"],
         "start_offset": -30, "depth": 60, "merge": True, "junction": "butt",
         "profile": port_root_profile()},
        {"id": "F3", "op": "extrude", "plane": "front", "after": ["F_ROOT"],
         "start_offset": -37.5, "depth": 75, "merge": True, "junction": "butt",
         "profile": {"type": "circle", "cx": 28, "cy": 0, "r": 14}},
    ])
    # Successive cuts start on the same actual left face; pick stays on each annulus.
    for fid, radius, depth, pick in [
            ("B1",5,55,0), ("B2",9,48,7), ("B3",10.5,14,10),
            ("B4",13.25,8,12)]:
        features.append({"id":fid, "op":"cut", "plane":"right", "start_offset":0,
                         "profile":{"type":"circle","cx":0,"cy":0,"r":radius},
                         "depth":depth,"through":False,"pick":[0,pick]})
    features.extend([
        {"id":"B5","op":"hole","type":"threaded","spec":"M20","plane":"right","start_offset":71,
         "positions":[[0,0]],"depth":16,"thread_depth":13,"through":False},
        {"id":"H3","op":"hole","type":"simple","diameter":9,"plane":"right",
         "start_offset":8,"depth":6,"through":False,"positions":flange_hole_positions()},
        {"id":"V_CONNECT","op":"hole","type":"simple","diameter":10,
         "on":"F3.top","depth":75,"through":False,"positions":[[28,0]]},
        {"id":"V_TOP","op":"hole","type":"threaded","spec":"M20",
         "on":"F3.top","depth":16,"thread_depth":13,"through":False,"positions":[[28,0]]},
        {"id":"V_BOTTOM","op":"hole","type":"threaded","spec":"M20",
         "on":"F3.bottom","depth":16,"thread_depth":13,"through":False,"positions":[[28,0]]},
        {"id":"C_TOP","op":"chamfer","target":"F3.top_edges","distance":2},
        {"id":"C_BOTTOM","op":"chamfer","target":"F3.bottom_edges","distance":2},
    ])
    return {"version":"2.0","unit":"mm","name":"阀体2-图纸约束重建诊断件",
            "requirements_id":"valve2_drawing19", "features":features,
            "review_reasons":[
                "接口与法兰的相切连接采用未注圆角范围下限R2推导；根部过渡暂覆盖Z±30（法兰高度60/2），过渡端部形状与范围需确认",
                "M30入口深度未单独标注，暂沿用8mm并保留确认；底孔按粗牙M30×3.5取26.5mm",
                "Φ18与Φ10之间的锥形过渡长度未唯一标注，当前为直台阶，需按剖面进一步确认",
                "未注R2~R3的根部圆角、左/右内孔C2及螺纹有效深13尚待逐项验收",
                "总体尺寸、孔轴与半径匹配不能替代孔深、螺纹、局部轮廓及流道连通验收"]}
