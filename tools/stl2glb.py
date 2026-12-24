# -*- coding: utf-8 -*-
"""二进制 STL → GLB（glTF 2.0，three.js 可直接加载）。纯标准库。

用法：python tools/stl2glb.py <in.stl> <out.glb>
说明：SolidWorks SaveAs4 导出的 STL 默认为二进制、毫米单位；
顶点按 1e-6 mm 容差合并成索引，输出 POSITION + 三角索引。
"""

import json
import struct
import sys
from pathlib import Path


def parse_binary_stl(path) -> list[tuple]:
    data = Path(path).read_bytes()
    if data[:5] == b"solid" and b"facet" in data[:200]:
        raise ValueError("这是 ASCII STL；本工具只处理二进制 STL（SolidWorks 默认导出即二进制）")
    if len(data) < 84:
        raise ValueError(f"STL 文件过小: {len(data)} B")
    n = struct.unpack_from("<I", data, 80)[0]
    expected = 84 + n * 50
    if len(data) < expected:
        raise ValueError(f"STL 长度不符: 声明 {n} 个三角面需要 {expected} B，实际 {len(data)} B")
    tris = []
    off = 84
    for _ in range(n):
        off += 12                                  # 法向量（重算，跳过）
        tris.append(struct.unpack_from("<9f", data, off))
        off += 36 + 2                              # 9 float + attribute
    return tris


def build_glb(tris) -> bytes:
    idx_map: dict = {}
    positions: list[float] = []
    indices: list[int] = []
    for tri in tris:
        for j in range(3):
            x, y, z = tri[j * 3: j * 3 + 3]
            key = (round(x, 6), round(y, 6), round(z, 6))
            i = idx_map.get(key)
            if i is None:
                i = len(positions) // 3
                idx_map[key] = i
                positions += [x, y, z]
            indices.append(i)
    pos = struct.pack(f"<{len(positions)}f", *positions)
    idx = struct.pack(f"<{len(indices)}I", *indices)
    pos += b"\x00" * ((4 - len(pos) % 4) % 4)
    idx += b"\x00" * ((4 - len(idx) % 4) % 4)

    xs, ys, zs = positions[0::3], positions[1::3], positions[2::3]
    gltf = {
        "asset": {"version": "2.0", "generator": "AI Modeling Robot stl2glb"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0},
                                    "indices": 1, "mode": 4}]}],
        "buffers": [{"byteLength": len(pos) + len(idx)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos), "target": 34962},
            {"buffer": 0, "byteOffset": len(pos), "byteLength": len(idx), "target": 34962},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(positions) // 3,
             "type": "VEC3", "min": [min(xs), min(ys), min(zs)],
             "max": [max(xs), max(ys), max(zs)]},
            {"bufferView": 1, "componentType": 5125, "count": len(indices), "type": "SCALAR"},
        ],
    }
    js = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(pos) + len(idx)
    out = struct.pack("<III", 0x46546C67, 2, total)          # glTF, version 2
    out += struct.pack("<II", len(js), 0x4E4F534A) + js      # JSON chunk
    out += struct.pack("<II", len(pos) + len(idx), 0x004E4942) + pos + idx
    return out


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    tris = parse_binary_stl(sys.argv[1])
    Path(sys.argv[2]).write_bytes(build_glb(tris))
    print(f"OK: {len(tris)} 三角面 → {sys.argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
