# -*- coding: utf-8 -*-
"""把延后圆角块移到 save_as 之后（保存后执行+二次保存）。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")
if "保存后的完成态文档上执行" in t:
    print("[SKIP] 已移动")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


block = '''    # 延后圆角：在完成态几何上重找边再倒（细节最后；建模中段创建偶发不生效）
    for (_dp, _dfid, _df, _dsrc, _dface) in deferred_fillets:
        try:
            z_edge = float(_dsrc["z1"] if _dface.startswith("top") else _dsrc["z0"])
            edges = _edges_on_profile_at_z(
                api.find_edges_at_z(model, z_edge), _dsrc["profile"])
            if not edges:
                warnings.append(f"{_dp}: 延后圆角没有找到边")
                continue
            feat, _via = _step(model, f"{_dp} 圆角 R{_df['radius']:g}",
                               lambda e=edges, r=_df["radius"]: api.fillet_edges(
                                   model, e, r))
            api.set_feature_name(feat, _dfid)
            print(f"[build-v2] {_dfid} 延后圆角 R{_df['radius']:g} ({len(edges)} 条边)")
        except Exception as exc:
            warnings.append(f"{_dp}: {exc}")

    api.rebuild(model)'''
new_block = '''    api.rebuild(model)'''

ins = '''    saved = session.save_as(path)
    # 延后圆角：保存后的完成态文档上执行（手工序列实测可靠），有变动再二次保存
    _fillet_applied = 0
    for (_dp, _dfid, _df, _dsrc, _dface) in deferred_fillets:
        try:
            z_edge = float(_dsrc["z1"] if _dface.startswith("top") else _dsrc["z0"])
            edges = _edges_on_profile_at_z(
                api.find_edges_at_z(model, z_edge), _dsrc["profile"])
            if not edges:
                warnings.append(f"{_dp}: 延后圆角没有找到边")
                continue
            feat, _via = _step(model, f"{_dp} 圆角 R{_df['radius']:g}",
                               lambda e=edges, r=_df["radius"]: api.fillet_edges(
                                   model, e, r))
            api.set_feature_name(feat, _dfid)
            _fillet_applied += 1
            print(f"[build-v2] {_dfid} 延后圆角 R{_df['radius']:g} ({len(edges)} 条边)")
        except Exception as exc:
            warnings.append(f"{_dp}: {exc}")
    if _fillet_applied:
        api.rebuild(model)
        session.save_as(path)
    if not saved:'''

oc, nc = crlf(block), crlf(new_block)
if t.count(oc) != 1:
    print("FAIL block", t.count(oc))
    sys.exit(1)
t = t.replace(oc, nc)
anchor = crlf('''    saved = session.save_as(path)
    if not saved:''')
if t.count(anchor) != 1:
    print("FAIL anchor", t.count(anchor))
    sys.exit(1)
t = t.replace(anchor, crlf(ins))
p.write_bytes(t.encode("utf-8"))
print("moved OK")
