# -*- coding: utf-8 -*-
"""阶段12 实机验证的期望体积（蒙特卡洛数值积分，numpy）。

V1：R1 凸台(x0..10, r19) ∪ R2 锥体(x14..48, r25→16.5) ∪ 根环 Ø28 埋入后柱体
    （(x-28)²+y²≤14², z16..25 —— 自动拆埋入段 z16..19 + 环 z19..25）
V2：同 R1/R2，根环 Ø37 不埋入（z19..25）—— 期望触发 partial 警告
运行: python tools/verify_stage12_volumes.py
"""
import math

import numpy as np

N = 40_000_000
rng = np.random.default_rng(20261021)


def union_volume(parts):
    xs = rng.uniform(0, 48, N)
    ys = rng.uniform(-25, 25, N)
    zs = rng.uniform(-25, 25, N)
    inside = np.zeros(N, dtype=bool)
    for p in parts:
        m = ~inside
        if p["kind"] == "xrev":
            r = p["r0"] + (p["r1"] - p["r0"]) * (xs - p["x0"]) / (p["x1"] - p["x0"])
            m &= (xs >= p["x0"]) & (xs <= p["x1"])
            m &= (ys * ys + zs * zs) <= r * r
        elif p["kind"] == "zcol":
            m &= ((xs - p["cx"]) ** 2 + ys * ys) <= p["r"] ** 2
            m &= (zs >= p["z0"]) & (zs <= p["z1"])
        inside |= m
    frac = inside.mean()
    err = math.sqrt(frac * (1 - frac) / N)
    vol = frac * 48 * 50 * 50
    return vol, vol * err / max(frac, 1e-12)


cone = {"kind": "xrev", "x0": 14, "x1": 48, "r0": 25.0, "r1": 16.5}
boss = {"kind": "xrev", "x0": 0, "x1": 10, "r0": 19.0, "r1": 19.0}

v1, e1 = union_volume([boss, cone, {"kind": "zcol", "cx": 28, "r": 14, "z0": 16, "z1": 25}])
v2, e2 = union_volume([boss, cone, {"kind": "zcol", "cx": 28, "r": 18.5, "z0": 19, "z1": 25}])

print(f"V1 期望体积 = {v1:.1f} ± {e1:.1f} mm³（Ø28 根环，埋入段 z16..19）")
print(f"V2 期望体积 = {v2:.1f} ± {e2:.1f} mm³（Ø37 根环，不埋入 z19..25）")
