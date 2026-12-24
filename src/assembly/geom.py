# -*- coding: utf-8 -*-
"""装配配合的几何式选面（C3）。

教训同源（diag_fillet_v3）：SelectByID2 按坐标拾取在装配体环境不可靠——
本模块不拾取，直接遍历组件体的面，用 **face.GetBox()** 的几何特征分类：
- 平面：对应坐标轴厚度近零，按极值和最大面积选六个正交基准面；
- 孔壁：dx≈dy 且 dz 明显大于径向 → 轴线平行 Z 的圆柱面，中心排序编号。

基准名仅用于本项目初始正交、仅平移的组件。任意旋转实例需要显式坐标变换，
不能用这些盒子分类证明已消除局部系/装配系歧义。
纯函数，离线可测。
"""

from __future__ import annotations


PLANAR_FACE_DIRECTIONS = {'top': (2, True), 'bottom': (2, False),
                          'left': (0, False), 'right': (0, True),
                          'front': (1, False), 'back': (1, True)}


def find_planar_face(face_boxes: list, which: str):
    """按初始姿态盒子找正交极值平面；不推断任意旋转基准或曲面语义。"""
    if which not in PLANAR_FACE_DIRECTIONS:
        raise ValueError('Unsupported orthogonal assembly datum: ' + str(which))
    axis, positive = PLANAR_FACE_DIRECTIONS[which]
    other = [i for i in range(3) if i != axis]
    planar = []
    for fb, ent in face_boxes:
        if abs(fb[axis+3] - fb[axis]) < 1e-7 and all(fb[i+3]-fb[i] > 1e-4 for i in other):
            planar.append((fb, ent))
    if not planar:
        return None
    key = max if positive else min
    target = key(fb[axis] for fb, _ in planar)
    cands = [(fb, ent) for fb, ent in planar if abs(fb[axis] - target) < 1e-6]
    cands.sort(key=lambda t: -(t[0][other[0]+3]-t[0][other[0]])*(t[0][other[1]+3]-t[0][other[1]]))
    return cands[0][1]


def find_hole_faces(face_boxes: list):
    """找轴线平行 Z 的圆柱孔壁，按 (cy, cx) 排序编号。返回 [(cx, cy, r, ent), ...]。"""
    holes = []
    for fb, ent in face_boxes:
        dx, dy, dz = fb[3] - fb[0], fb[4] - fb[1], fb[5] - fb[2]
        if dx <= 1e-6 or dy <= 1e-6 or dz <= 1e-6:
            continue
        if abs(dx - dy) <= 1e-6 and dz > 1e-7 and dx > 1e-4:
            holes.append(((fb[0] + dx / 2, fb[1] + dy / 2), dx / 2, ent))
    holes.sort(key=lambda t: (round(t[0][1], 6), round(t[0][0], 6)))
    return [(c[0], c[1], r, ent) for c, r, ent in holes]


def body_face_boxes(comp) -> list:
    """组件体 → [(face.GetBox(), entity), ...]。GetBody 为空时回退 GetModelDoc2。"""
    out = []
    bodies = []
    try:
        b = comp.GetBody()
        if b is not None:
            bodies = [b]
    except Exception:
        bodies = []
    if not bodies:
        try:
            from bridge.sw_session import cast as _cast
            part = _cast(comp.GetModelDoc2(), "IPartDoc")
            bodies = part.GetBodies2(0, False) or ()
        except Exception:
            bodies = ()
    for body in bodies:
        try:
            from bridge.sw_session import cast as _cast
            body = _cast(body, "IBody2")
        except Exception:
            pass
        for f in (body.GetFaces() or ()):
            try:
                from bridge.sw_session import cast as _cast
                face = _cast(f, "IFace2")
                ent = _cast(f, "IEntity")     # 强类型实体：Select4 才能正确 marshal
                out.append((tuple(float(v) for v in face.GetBox()), ent))
            except Exception:
                continue
    return out
