# -*- coding: utf-8 -*-
"""LLM → JSON 建模指令适配层（阶段2 的自然语言入口）。

支持任意 OpenAI 兼容端点，密钥从项目根 .env 读取（参考 .env.example）：
- DEEPSEEK_API_KEY   → https://api.deepseek.com （deepseek-chat）
- DASHSCOPE_API_KEY  → 通义千问兼容模式（qwen-plus）
- OPENAI_API_KEY     → OpenAI
未配置密钥时请直接使用 examples/*.json 离线指令路径。
"""

import json
import os
import re
from pathlib import Path

try:                                    # sys.path 指向 src/
    from ai.instruction_schema import (FEATURE_OPS, V2_INSTRUCTION_SCHEMA, parse_json_object,
                                       response_format)
except ImportError:                     # 从项目根 import src.core...
    from src.ai.instruction_schema import (FEATURE_OPS, V2_INSTRUCTION_SCHEMA,
                                           parse_json_object, response_format)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _response_modes():
    """结构化输出模式序列；AIMR_JSON_SCHEMA=1 时先试 json_schema。

    最终都会回退到“不带 response_format”，兼容不支持结构化输出的端点。
    """
    if os.getenv("AIMR_JSON_SCHEMA", "0") == "1":
        return ("schema", "object")
    return ("object",)


def _chat_json(client, model: str, messages: list, *, temperature: float = 0.0,
               schema: dict = None, retries: int = 1) -> dict:
    """调用 chat.completions 并要求 JSON；response_format 逐级降级。

    降级顺序：json_schema（可选）→ json_object → 不带 response_format。
    每次解析失败会追加一条“只输出 JSON”的提醒再试。
    """
    formats = []
    for mode in _response_modes():
        try:
            formats.append(response_format(mode, schema=schema))
        except Exception:
            pass
    formats.append(None)

    last = None
    base = list(messages)
    for fmt in formats:
        msgs = list(base)
        for _attempt in range(max(1, retries)):
            kwargs = {"model": model, "messages": msgs,
                      "temperature": float(temperature)}
            if fmt is not None:
                kwargs["response_format"] = fmt
            try:
                resp = client.chat.completions.create(**kwargs)
            except Exception as exc:        # provider 不支持该 response_format
                last = exc
                break                        # 换下一种格式
            try:
                from core import ai_protocol as _ai_proto
            except ImportError:
                from src.core import ai_protocol as _ai_proto
            content = _ai_proto.extract_provider_text(resp)
            try:
                parsed = parse_json_object(content)
                if schema is V2_INSTRUCTION_SCHEMA:
                    norm = _ai_proto.normalize_instruction_payload(parsed)
                    return norm["instruction"]
                return parsed
            except Exception as exc:
                last = exc
                msgs = msgs + [{"role": "user", "content":
                                "上一次输出无法解析为 JSON。只输出一个合法的 JSON 对象，"
                                "禁止解释文字或 markdown 围栏。"}]
    raise RuntimeError(f"LLM 未返回可解析的 JSON：{last}")

SYSTEM_PROMPT = """你是一名严格遵守中国国家标准（现行有效版本）的机械设计工程师，负责把自然语言需求转换为 SolidWorks 建模指令 JSON。
所有设计必须遵循：
1. 投影体系：第一角投影（GB/T 4458.1-2002）。
2. 尺寸标注：GB/T 4458.4-2003，不出现封闭尺寸链。
3. 公差与配合：基孔制优先，符合 GB/T 1800.1-2020 / GB/T 1800.2-2020；几何公差符合 GB/T 1182-2018。
4. 表面结构：GB/T 131-2006。
5. 标准件：螺纹 GB/T 196，通孔 GB/T 5277，倒角圆角 GB/T 6403.4 推荐系列。
6. 图纸格式：GB/T 14689-2008、GB/T 10609.1-2008（工程图阶段使用）。
7. 单位：所有尺寸一律毫米(mm)。

你只能输出一个 JSON 对象（Schema v1，禁止任何解释文字或 markdown 围栏）：
{
  "version": "1.0",
  "unit": "mm",
  "name": "零件名（简短，不含特殊符号）",
  "base_feature": {
    "plane": "front",
    "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
    "holes": [{"spec": "M6", "pos": [15, 15]}],
    "feature": "boss_extrude",
    "depth": 8
  },
  "fillets": [{"edges": "vertical_corners", "radius": 5}]
}
字段规则：
- profile 支持 {"type":"rect","x","y","w","h"} 或 {"type":"polygon","points":[[x,y],...]}（点按顺序围成闭合轮廓，首尾不重复）；
- holes 可省略；spec 用 M 系列，fit 可选 fine/medium/coarse（省略则 medium），系统按 GB/T 5277 自动解析通孔直径；pos 为孔中心坐标；
- 圆角 radius 必须取 GB/T 6403.4—2008 表 1 系列值（0.1/0.2/0.3/0.4/0.5/0.6/0.8/1/1.2/1.6/2/2.5/3/4/5/6/8），edges 用 vertical_corners；
- 图纸重建不得猜测尺寸或单位；缺失或歧义写入 review_reasons，等待需求闭合。
  新设计的参数选择必须有明确依据，并记录为设计选择，不冒充图纸已知值；
- 可选字段（仅当需求明确涉及公差/尺寸链时才输出）：
  "tolerances": [{"nominal_mm":10,"band":"H7","kind":"hole"}]，
  "dimensions": [{"id":"D1","from":"A","to":"B","value":120,"kind":"size"}]；
  只允许 H/h/JS/js 公差带由系统计算，其他代号原样保留（系统会标注“数据未入库”）。
示例输出：
{"version":"1.0","unit":"mm","name":"底板-120x60x8","base_feature":{"plane":"front","profile":{"type":"rect","x":0,"y":0,"w":120,"h":60},"holes":[{"spec":"M6","pos":[15,15]},{"spec":"M6","pos":[105,15]},{"spec":"M6","pos":[15,45]},{"spec":"M6","pos":[105,45]}],"feature":"boss_extrude","depth":8},"fillets":[{"edges":"vertical_corners","radius":5}]}
"""

SYSTEM_PROMPT_V2 = """你是一名严格遵守中国国家标准（现行有效版本）的机械设计工程师，负责把自然语言需求转换为 SolidWorks 建模指令 JSON（Schema v2 特征树）。
所有设计必须遵循：
1. 第一角投影 GB/T 4458.1-2002；尺寸标注 GB/T 4458.4-2003，不出现封闭尺寸链。
2. 公差与配合 GB/T 1800.1-2020 / GB/T 1800.2-2020；几何公差 GB/T 1182-2018；表面结构 GB/T 131-2006。
3. 螺纹 GB/T 196，通孔 GB/T 5277，倒角圆角 GB/T 6403.4 表 1 系列。
4. 单位：所有尺寸一律毫米(mm)。

只输出一个 JSON 对象（禁止解释文字或 markdown 围栏），顶层结构：
{"version":"2.0","unit":"mm","name":"零件名（简短，不含特殊符号）","features":[...按执行顺序...]}

每个特征：id（唯一）、op（__FEATURE_OPS__）。
定位二选一：plane(front|top|right)+start_offset，或 on:"F2.top"（面引用；
只能引用前面已出现的 extrude，面支持 top/bottom/left/right/front/back）。

- extrude：profile + depth + merge(默认 true)；可选 draft_angle（度）；斜向拉伸用
  tilt_axis("x"|"y") + tilt_angle（仅 plane:front，不能与 on/draft_angle 同用）。
  基准面草图坐标映射（严禁混淆！）：
  • plane:"front"：草图 (u,v)=(X,Y)，沿 +Z 拉伸 [start_offset, start_offset+depth]。
  • plane:"top"：草图 (u,v)=(X,-Z)（注意 v=-Z，向前伸到 +Z 写负 v），沿 +Y 拉伸 [start_offset, start_offset+depth]。
  • plane:"right"：草图 (u,v)=(-Z,Y)（注意 u=-Z），沿 +X 拉伸 [start_offset, start_offset+depth]。
  • 轴向与深度防错：凡需求明确沿全局 Z 轴（如底面在 Z=0、同轴阶梯圆盘/轴线为 Z 轴），必须优先用 plane:"front" 逐层拉伸（沿 +Z），严禁误用 plane:"front" + revolve axis:"y"（会绕全局 Y 轴而非 Z 轴！）；盲槽与盲孔的 depth 为从起始面起算的精确切削深度（不含过切余量，剩余底厚 = 板厚 − 深度）。
  面引用定位提醒（极易出错！）：
  • 内部凸台、加强筋或与外壳齐平的子实体（高度从底面起算），必须用 plane:"front", start_offset:0（或底板厚），严禁错用 on:"F1.top"（会叠在 Z=depth 顶面上导致总厚翻倍！）。
  • on:"Fid.right"/"Fid.left" 的局部坐标为 (u,v)=(Y,Z)，其中 v 就是世界 Z（若 Fid 占 Z∈[0,D]，则 v 必须取 [0,D]，不可误写 [-D/2,D/2]！）。若两块沿同一 Z 轴延伸，优先直接都在 plane:"front", start_offset:0 上用同一世界 XY 坐标建，最稳妥。
  profile 支持：
  • {"type":"rect","x","y","w","h"}、{"type":"circle","cx","cy","r"}、{"type":"polygon","points":[[x,y],...]}（点按顺序闭合，首尾不重复）；
  • 多圆角/异形法兰轮廓（强烈推荐，支持凸角与凹角，自动计算精确切点、圆心与方向）：
    {"type":"rounded_polygon","points":[[x0,y0,r0],[x1,y1,r1],...]}（r=0 为尖角，也可顶层设默认 "radius":R）；
  • 双圆外公切连杆/摇臂/腰圆槽（强烈推荐，自动求精确外公切线与端点圆弧）：
    {"type":"tangent_hull","circles":[{"cx":x1,"cy":y1,"r":r1},{"cx":x2,"cy":y2,"r":r2}]}；
  • 原生曲线轮廓 {"type":"path","start":[x,y],"segments":[{"type":"line","to":[x,y]},
    {"type":"arc","to":[x,y],"radius":R,"clockwise":true}],"tangent_joins":[]}（也支持传 "center":[cx,cy]；
    遇到斜切圆弧或大半径过渡弧 R50/R60/R80 时，**强烈建议写 "radius":R + "clockwise":true/false 省略手算 center**，由系统解析精确圆心，可选 "large_arc":false）。
  path 每段从上一段终点开始，最后 to 必须回到 start，且不得自交、不得折返重叠；
  若手写 center，圆弧端点到圆心距离必须严格相等。
  图纸结构圆弧（含大于 8mm 或非表 1 系列的外轮廓圆角、耳板半圆头、环槽、键槽端半圆）必须直接用草图 rounded_polygon / tangent_hull / path(arc) 或 rect+circle 合并建出，不得用 polygon 采样替代，也严禁改用 op:"fillet"！
- cut：profile + through(true) 或 depth；可选 draft_angle（不要写 merge 字段）。
  跨平面或偏置切除（如 top/right 基准面切除，或 front 面 start_offset>0 切槽）必须显式设
  "from_plane": true：此时 front 用世界 (X,Y) 起点 start_offset=Z，top 用世界 (X,+Z) 起点 start_offset=Y，
  right 用世界 (Y,Z) 起点 start_offset=X；默认 reverse=false 朝负轴切，朝正轴（如 +Y/+Z/+X）切设 "reverse": true。
  重要区分（严禁因“俯视图/顶面”字样误把 Z 轴切削写成 plane:"top"！）：
  • 沿全局 **Z 轴** 打孔或从 +Z 顶面向下开键槽/盲腔（如底板竖直孔、轴顶部 +Z 侧平键槽 Z=R 向下切至槽底 Z=R-t）→ 必须用 `plane:"front", from_plane:true, start_offset:z_top, reverse:false`（草图坐标为世界 `(X,Y)`，沿 `-Z` 切入 `depth`）或 `on:"F1.top"`；**严禁写成 `plane:"top"`**（否则会切到 +Y 侧面旋转 90°）！
  • 仅当沿全局 **Y 轴** 打水平孔或从 +Y 侧面（Y=y_max）沿 `-Y` 切槽时，才用 `op:"cut", plane:"top", from_plane:true`（草图坐标为世界 `(X,+Z)`，`start_offset=y_face`）。
  • 沿全局 **X 轴** 打水平销孔/侧向油孔（如从右侧面 X=x_max 沿 `-X` 切入）→ 用 `op:"cut", plane:"right", from_plane:true`（草图坐标为世界 `(Y,Z)`，`start_offset=x_face`）。
  • 盲切/键槽严禁误填 `start_offset:0` 导致槽被埋在实体中心！
- hole：positions:[[x,y],...] + through 或 depth；四类（注意区分平底沉头孔与锥形沉孔！）：
  simple：diameter 或 spec（spec 按 GB/T 5277 自动解析通孔直径）；
  counterbore（圆柱平底阶梯沉头孔，如沉孔 Ø15 深 9 + Ø9 通孔）：必填 diameter + cb_diameter + cb_depth，严禁误写成 countersink；
  countersink（锥形沉孔，90° 倒锥口）：必填 diameter + cs_diameter + cs_angle(默认 90)，不支持 cs_depth；
  threaded：spec（M 系列，按 GB/T 196 粗牙底孔 d−P 建模并默认补装饰螺纹）；
          未入库螺纹（如 G1/4）必须显式给 tap_drill（底孔）与 thread_diameter（公称）。
- 图纸尺寸缺失或矛盾拒猜铁律：若工程图缺少关键尺寸，或不同视图同一轴向存在尺寸链矛盾（例如主视图标总高 56、侧视图标底厚 12 + 立高 40 = 52 之和不等），严禁自行取舍或猜测，必须输出 {"version":"2.0","unit":"mm","name":"待核对零件","features":[],"review_reasons":["逐条写明具体缺失或矛盾的视图尺寸"]}！
- fillet：仅用于 3D 棱边工艺倒圆，target:"Fid.vertical_corners" + radius（必须为 GB/T 6403.4 表 1 系列 0.1~8.0；>8mm 或结构轮廓圆弧一律画入草图 path，不用 op:fillet）。**严禁画蛇添足：若用户需求或工程图未明确标注圆角（R）/倒角（C），严禁擅自添加 op:"fillet" 或 op:"chamfer" 特征！**
- chamfer：target:"Fid.top_edges"|"Fid.bottom_edges"|"Fid.vertical_corners"
  + distance（GB/T 6403.4 表 1 系列）+ angle(默认 45)；仅用于 Z 轴拉伸体的端面/竖棱，回转体的端面倒角应直接画入 revolve 半剖面草图；同样严禁在未要求倒角时擅自添加！
- pattern：type:"linear"|"circular" + source:"H1"（或 id 数组）+ count(≥2)。
  linear 需要 direction("x"|"y"|"z" 或 [dx,dy,dz]) 与 spacing；
  circular 可选 center:[cx,cy] 与 angle(默认 360)。
- revolve：支持 `plane:"front"` + `axis:"x"|"y"`，或**沿全局 Z 轴回转的同轴阶梯轴/空心轴**直接用 `plane:"right", axis:"z"`（草图 `(u,v)=(-Z, r)`，或直接在 `plane:"front"` 用逐段同轴圆拉伸 + `hole` 通孔，二者均可一次通过！）；profile 半剖面轮廓必须完全在轴线一侧、无自交折返（从轴线上一点或内孔半径 r_in 出发，沿外轮廓单调走到另一端闭合回 start）。
  跨平面 L 形/U 形支座立墙须用 `merge:true` 且确保立墙底面与底板顶面完全接触（如底板 Z=0..12，立墙 start_offset=12 且 Y 范围落在底板内），严禁悬空分离成多实体！
  整根同轴阶梯轴/带环槽轴优先合并为**单个 revolve 特征**一次成型，把两端 C 倒角与环形圆弧槽直接画进同一条闭合半剖面 path 中（端面倒角务必单调推进：左端 [0,0]→[0,R-C]→[C,R]，右端 [L-C,R]→[L,R-C]→[L,0]，切勿先到 [L,R] 再折返导致自交！），无需额外 chamfer 或 cut_revolve。
  示例（沿 X 轴 Ø20×40 带两端 C1 倒角光轴，axis 必须填 "x"）：
  {"id":"F1","op":"revolve","plane":"front","axis":"x","angle":360,"merge":false,
   "profile":{"type":"path","start":[0,0],"segments":[
     {"type":"line","to":[0,9]},{"type":"line","to":[1,10]},{"type":"line","to":[39,10]},
     {"type":"line","to":[40,9]},{"type":"line","to":[40,0]},{"type":"line","to":[0,0]}]}}
- sphere：center:[cx,cy]（缺省 [0,0]）+ diameter + merge。
- cut_sweep：封闭 profile + 开放三维 path + verification_checks（独立验收项ID）。
  path 用 {"start":[x,y,z],"segments":[{"type":"line","to":[x,y,z]},
  {"type":"arc","mid":[x,y,z],"to":[x,y,z]}]}；相邻段须相切，起点须穿过
  无偏置基准面上的轮廓，起始方向垂直该面；不支持 on、反向、偏置或倾斜。
- cut_revolve：profile + axis + verification_checks；仅 front 基准面、无偏置、
  整周360度切除，不能禁用 merge；必须绑定独立关键截面验收，不仅检查体积。
  注意核对空心件内外径与壁厚 t（外半径 R_out = R_in + t），严禁让 cut_revolve 切除半径 ≥ revolve 外壁半径导致筒壁被切穿断开！
  （简单空心套筒/阀座优先把内外孔轮廓直接画进单个 revolve 闭合半剖面，免去额外 cut_revolve。）
- shell（抽壳）：thickness(>0 mm) + open_faces(["F1.top"] 或 ["F1.top","F1.bottom"]，开口面数组，空数组为封闭空腔) + outward(默认 false 向内抽壳)；
  薄壁箱体、壳体、罩盖、空心放样管优先用「实心外形 + shell」一步掏空，避免手写复杂内腔偏移轮廓。
- mirror（镜像）：mirror_plane("right"|"top"|"front" 或面引用 "F1.right") + plane_offset(默认 0) + source(["F2","H1"]，mirror_body=false 时必填) + mirror_body(true 时镜像整实体) + merge(默认 true)；
  左右/上下对称支架、双耳底板、对称凸台可只建半边再用 mirror_body=true 或 source 一步镜像。
- sweep（加料实体扫描）：无偏置 plane(front/top/right) + 封闭 profile + 开放切向三维 path（与 cut_sweep 相同，path.start 必须落在该无偏置基准面上且首段方向严格垂直该面：沿 Z 起步用 front 且 start.z=0，沿 Y 起步用 top 且 start.y=0，沿 X 起步用 right 且 start.x=0；截面圆心须按该基准面坐标对齐 path.start）+ 可选 wall_thickness(薄壁空心弯管，设 wall_thickness 即可一次成型无需再写 cut_sweep) + merge(默认 true)；
  适合弯管、管接头、弧形手柄与轮辐。
- loft（多截面放样）：plane(front/top/right) + sections(2~12 个平行截面，每项 {"offset": mm, "profile": 封闭轮廓}，offset 严格单调) + 可选 wall_thickness(薄壁锥筒/异形管) + merge(默认 true)；
  适合方转圆过渡接头、圆锥体、渐缩阀盖与异形壳体。
- rib（加强筋）：plane(front/top/right)+start_offset（或 on 面引用）+ points([[u0,v0],[u1,v1]]，仅画 2 点开放斜边折线，严禁把两面墙的直角顶点也画成 3 点 L 形！) + thickness(>0 mm) + side("both"|"left"|"right") + direction("parallel"经典三角肋板|"normal"垂直箱底筋) + 可选 flip_material(默认 null 自动向实体一侧填充) + draft_angle；
  适合平面 L 形支座三角加强筋；若三角加强肋连接圆柱管壁与法兰（贴合曲面），优先直接用闭合三角形 polygon 的 op:"extrude"（start_offset=-thickness/2, depth=thickness, merge=true，底边向管壁内埋入 2~3 mm 防零厚度缝），比 rib 更稳妥！
- helix（螺旋扫描）：plane(front/top/right) + start_offset + cx/cy + diameter(螺旋基圆直径) + pitch(螺距，必须严格大于截面轴向高度防自交！) + revolutions(圈数) + mode("add"弹簧/外螺纹凸牙 | "cut"真实螺旋切槽/外螺纹牙槽) + clockwise(默认 true 右旋) + reverse(默认 false) + start_angle(默认 0) + taper_angle(锥度角，默认 0) + section({"type":"circle","diameter":d} 或 {"type":"rect","w":w,"h":h} 或 {"type":"polygon","points":[[dr,da],...]}，其中 dr 为径向偏移、da 为轴向偏移)；
  适合圆柱/圆锥压缩弹簧、螺旋油槽与真实三维螺纹（需先有圆柱主体再 mode:"cut"）。
- angled（任意偏置斜基准面拉伸/切除）：base_plane(front/top/right) + plane_offset(偏置 mm，可非零！) + tilt_axis(front 选 x/y，top 选 x/z，right 选 y/z) + tilt_angle((-89,89) 非零度) + mode("extrude"|"cut") + profile(任意封闭轮廓) + depth(或 cut 时 through:true) + reverse + merge + draft_angle；
  适合斜装法兰、斜耳板、斜向支座与斜切槽/斜孔。
- 【多向相贯空腔铸件 / 三通阀体黄金法则】：
  1. 先造全外形合体：先建主壳体（如竖直 revolve/extrude）+ 侧支管与法兰（plane:"right"/"top" 拉伸，支管起点略埋入主壳内 3~5 mm 防楔形缝）+ 加强筋 rib；
  2. 最后再逐向掏腔：单侧支管向主腔掏孔时，严禁用 through:true 把主壳对面实体外壁打穿！必须用 from_plane:true + start_offset（支管端面坐标）+ 精确盲切 depth 止于中心主腔（或阀座隔板）。
  3. 剖视图（Section A-A/B-B）中，带剖面斜线处为实体壁，空白处为内腔/通孔；圆周法兰孔数以端视图/俯视图标注为准。
- requirements_id 可为已登记需求表ID或 file:工作区相对路径.json；必须引用已有
  独立需求文件，禁止编造文件路径；领域校验器仍检查文件、路径边界和几何约束。

规则：
- 引用只能指向前面已出现的特征；id 不得重复。
- 建模顺序按「主体先行」：基体与结构加料（凸台/管口/法兰）→ 成形切除 → 孔，
  圆角/倒角永远放最后（执行器会自动分层重排，但仍请按此顺序输出）。
- 【多层阶梯/带切槽壳体先全增材后切除铁律】：建多级阶梯座、带底部缺口或法兰槽体时，必须先把从下到上全部实体增材层（底座、阶梯圆柱、顶法兰、凸台、立柱）建完合并，最后再统一做底部缺口、侧面切槽、内腔掏空与螺孔！严禁在已有切槽边壁相切处合并拉伸（易触发 SolidWorks Parasolid 零厚度报错），且每级增材在 start_offset 处必须与下层实体有真实接触面积（不得悬空在已掏出的大孔上方）。
- 加料特征禁止平贴曲面/斜面起步：优先用 on 面引用（平面接触）；必须用
  plane+start_offset 落在曲面/斜面上时，给 embed（mm，埋入既有实体的深度），
  执行器会自动拆成“埋入段+外形段”消除楔形缝。
- 新设计避免两特征近相切布置；图纸重建必须按图，不得为易建模擅自偏开。
- 图纸重建不得猜尺寸、单位或擅自移动图纸几何；不确定项写 review_reasons。
  新设计的参数选择须有依据并记录，单位未确认时不生成可执行几何。
- 半径/倒角只用 GB/T 6403.4 表 1 值：0.1/0.2/0.3/0.4/0.5/0.6/0.8/1/1.2/1.6/2/2.5/3/4/5/6/8。
- 孔 spec 必须是 GB/T 5277 表内 M 规格（M1~M24）；不确定就用显式 diameter。
- 外螺纹段（如 M25×1.5、M10×0.5）直接按公称直径画成平滑圆柱回转段，严禁输出 cosmetic_thread / thread 等不存在的 op。

示例（120×60×10 底板 + 60×40 凸台 + 2×Ø10 通孔 + R2 圆角）：
{"version":"2.0","unit":"mm","name":"底板-凸台","features":[
 {"id":"F1","op":"extrude","plane":"front","start_offset":0,
  "profile":{"type":"rect","x":0,"y":0,"w":120,"h":60},"depth":10,"merge":false},
 {"id":"F2","op":"extrude","on":"F1.top",
  "profile":{"type":"rect","x":30,"y":10,"w":60,"h":40},"depth":8,"merge":true},
 {"id":"H1","op":"hole","on":"F1.top","diameter":10,
  "positions":[[15,30],[105,30]],"through":true},
 {"id":"R1","op":"fillet","target":"F1.vertical_corners","radius":2}
]}
""".replace("__FEATURE_OPS__", "|".join(FEATURE_OPS))

REPAIR_PROMPT_V2 = """你上一次输出的建模指令**未通过国标校验或在 SolidWorks 中执行失败**。请输出**修正后的完整 JSON 指令**，只输出 JSON。

失败信息：
- 阶段：{stage}
- 步骤：{step}
- 错误：{message}
- SolidWorks / 国标校验详情：{sw_detail}

上一次的指令：
{instruction}

修正要求：
1. 对照原图/报错详情定向修正导致失败或尺寸偏差的特征，保留正确特征与 name。
2. 严格符合 System 消息里的 Schema v2：features[] 按执行顺序、id 唯一、基准面坐标映射准确；
   面引用写 "F2.top"；孔用 type + positions；cut 不写 merge。
3. op:"fillet"/op:"chamfer" 仅限 GB/T 6403.4 表 1 系列值（0.1~8.0）；凡 >8mm 或非表 1 系列的结构圆弧，必须删除该 fillet 并改画进对应草图 path(arc) 或 rect+circle 组合；回转件端面倒角直接画进 revolve 半剖面。
4. 遇到圆弧端点半径不一致或 path 自交报错时，逐段核对每段起终点与圆心坐标（dist(start,center)==dist(to,center)），每个 90° 圆角单独写一段 arc，并确保首尾闭合不折返。
5. 如果 sw_detail.compliance 里有 findings，按每条 finding 的 path / expected / suggestion 定点修正。
6. 如果 finding 的 data_status 是 "not_ingested"，**保留原公差带，不要编造上下偏差**。
7. 若报错含 "StartOffset 拉伸失败"、零厚度、悬空或某切除吞没了实体：优先把所有 extrude 增材特征移到 cut 之前（删除指向不相交 cut 的 after 依赖），核查每级 extrude 在 start_offset 处与下层实体是否存在有效接触面积，并确保内孔切除半径严格小于对应筒壁外半径。
8. 若 stage 为 "step_acceptance" 或 sw_detail 含独立 STEP 几何实测偏差（如 AXIS_MISMATCH、BOUNDS_MISMATCH、BOSS_STEP_MISMATCH、POCKET_DEPTH_MISMATCH、HOLE_MISSING、HOLE_POS_MISMATCH、HOLE_DEPTH_MISMATCH、BLIND_HOLE_PIERCED、THIN_FLOOR、THIN_EDGE_WALL 等）：必须严格对照每条实测偏差与修正指引，定向修正基准面方向（全局 Z 轴用 plane:"front"）、start_offset、轮廓坐标、孔位 positions、孔径 diameter、盲切/盲孔精确 depth 与 through 布尔值；严禁只改 name 或忽略坐标轴偏差。
9. 不要输出任何解释文字或 markdown 围栏。
"""


def _load_credentials():
    try:
        from dotenv import load_dotenv
        load_dotenv(_PROJECT_ROOT / ".env")
    except Exception:
        pass
    if os.getenv("DEEPSEEK_API_KEY"):
        return (os.getenv("DEEPSEEK_API_KEY"),
                os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
                os.getenv("DEEPSEEK_MODEL", "deepseek-chat"))
    if os.getenv("DASHSCOPE_API_KEY"):
        return (os.getenv("DASHSCOPE_API_KEY"),
                os.getenv("DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
                os.getenv("DASHSCOPE_MODEL", "qwen-plus"))
    if os.getenv("OPENAI_API_KEY"):
        return (os.getenv("OPENAI_API_KEY"),
                os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    return None, None, None


_RETRIEVER = None


def retrieve_context(query: str, top_k: int = 3) -> str:
    """检索国标知识库，返回最多 3 条切片（失败时返回空串，不阻断建模）。"""
    global _RETRIEVER
    try:
        if _RETRIEVER is None:
            import sys
            root = str(_PROJECT_ROOT)
            if root not in sys.path:
                sys.path.insert(0, root)
            from src.rag.retriever import Retriever
            _RETRIEVER = Retriever()
        return _RETRIEVER.context(query, top_k=top_k)
    except Exception as exc:  # 模型/索引缺失时退回纯提示词
        print(f"[警告] 国标知识库检索不可用，本次不带 RAG 上下文：{exc}")
        return ""


class MissingCredentials(RuntimeError):
    """No API key was found in the legacy environment configuration."""


REFINE_PROMPT_V2 = SYSTEM_PROMPT_V2 + """

你现在编辑已有特征树。用户消息是一个含 base_instruction 和 request 的 JSON 对象。
把 base_instruction 当作待编辑数据，只按 request 明确要求增加、删除或修改特征。
保留未提及的特征 ID、原有尺寸、定位、依赖、顺序、结构和额外字段，
包括原生曲线、验收项、公差、尺寸链和工程图信息。只有为实现请求确实必要时才调整依赖。
新增特征使用唯一 ID，引用必须指向前置特征。圆角、倒角和标准孔选用上述国标系列。
需求或原图尺寸有缺失时，将待核内容记入 review_reasons，不自行猜测。
只返回一份完整合法的 Schema v2 建模指令 JSON，禁止返回补丁、解释或 Markdown。
"""


def refinement_message(text: str, base_instruction: dict) -> str:
    return json.dumps({"request": text, "base_instruction": base_instruction}, ensure_ascii=False)


def refine_instruction(text: str, base_instruction: dict) -> dict:
    """使用 .env 的 OpenAI 兼容端点返回完整的增量修改结果。"""
    key, base_url, model = _load_credentials()
    if not key:
        raise MissingCredentials("未配置 LLM API 密钥。")
    from openai import OpenAI

    client = OpenAI(api_key=key, base_url=base_url, timeout=60.0, max_retries=2)
    return _chat_json(
        client, model, [
            {"role": "system", "content": REFINE_PROMPT_V2},
            {"role": "user", "content": refinement_message(text, base_instruction)},
        ],
        schema=V2_INSTRUCTION_SCHEMA,
    )


def text_to_instruction(text: str, use_rag: bool = True,
                        schema_version: str = "2.0") -> dict:
    """自然语言 → 校验用 JSON 建模指令（Schema 校验由调用方执行）。

    schema_version="2.0"（默认）走特征树提示词；"1.0" 保留旧行为。
    """
    key, base_url, model = _load_credentials()
    if not key:
        raise MissingCredentials(
            "未配置 LLM API 密钥。请在项目根目录创建 .env（参考 .env.example），"
            "或改用离线指令路径：python run_build.py examples/baseplate.json"
        )
    from openai import OpenAI
    # 凭据经 SDK 标准环境变量机制传入（与 fix_instruction 一致），源码不出现字面量赋值
    import os as _os
    _os.environ["OPENAI_API_KEY"] = key
    client = OpenAI(base_url=base_url, timeout=60.0, max_retries=2)
    context = retrieve_context(text) if use_rag else ""
    user = text if not context else (
        "【国标依据（检索结果，最多 3 条；以现行标准条文为准）】\n"
        f"{context}\n\n【用户需求】\n{text}")
    is_v2 = str(schema_version).startswith("2")
    system = SYSTEM_PROMPT_V2 if is_v2 else SYSTEM_PROMPT
    return _chat_json(
        client, model,
        [{"role": "system", "content": system},
         {"role": "user", "content": user}],
        temperature=0.1,
        schema=V2_INSTRUCTION_SCHEMA if is_v2 else None,
    )


REPAIR_PROMPT = """你上一次输出的建模指令**未通过国标校验或在 SolidWorks 中执行失败**。请输出**修正后的完整 JSON 指令**，只输出 JSON。

失败信息：
- 阶段：{stage}
- 步骤：{step}
- 错误：{message}
- SolidWorks / 国标校验详情：{sw_detail}

上一次的指令：
{instruction}

修正要求：
1. 只改**导致失败的那一部分**，其余字段保持不变（包括 name）；
2. 严格符合 System 消息里的 Schema v1：profile 用 rect / polygon，孔放 holes[]，圆角放 fillets[]；
3. 圆角 radius 必须取 GB/T 6403.4 表 1 系列值（0.1~8.0）；孔 spec 必须是 GB/T 5277 表内的 M 规格；
4. 如果 sw_detail.compliance 里有 findings，按每条 finding 的 path / expected / suggestion 定点修正；
5. 如果 finding 的 data_status 是 "not_ingested"，**保留原公差带，不要编造上下偏差**；
6. 不要输出任何解释文字或 markdown 围栏。
"""


def _extract_json(content: str) -> dict:
    """兼容旧接口：用配平扫描器解析（比 find/rfind 稳）。"""
    return parse_json_object(content)


def fix_instruction(instruction: dict, error: dict | None = None, *,
                    system: str | None = None, user: str | None = None,
                    temperature: float = 0.0) -> dict:
    """把「原指令 + 失败信息」交给 LLM，拿一份修正后的 JSON。

    默认行为：用 REPAIR_PROMPT 组装修正请求（阶段 2/4 自愈链路）。
    Wave 3 扩展（C2）：system/user/temperature 可覆盖 —— edit_instruction
    复用本函数的客户端与解析链路做自然语言增量编辑。
    返回的是**未校验**的 dict —— 校验由调用方统一做。
    """
    key, base_url, model = _load_credentials()
    if not key:
        raise RuntimeError(
            "未配置 LLM API 密钥，无法自动修正指令。请在项目根目录创建 .env"
            "（参考 .env.example），或手工修改 JSON 后重跑。"
        )
    from openai import OpenAI
    # 凭据经 SDK 标准环境变量机制传入，源码不出现字面量赋值
    import os as _os
    _os.environ["OPENAI_API_KEY"] = key
    client = OpenAI(base_url=base_url, timeout=60.0, max_retries=2)
    is_v2 = str((instruction or {}).get("version")) == "2.0"
    if system is None:
        system = SYSTEM_PROMPT_V2 if is_v2 else SYSTEM_PROMPT
    if user is None:
        tpl = REPAIR_PROMPT_V2 if is_v2 else REPAIR_PROMPT
        user = tpl.format(
            stage=(error or {}).get("stage", "build"),
            step=(error or {}).get("step", "未知"),
            message=(error or {}).get("message", ""),
            sw_detail=json.dumps((error or {}).get("sw_detail") or {}, ensure_ascii=False),
            instruction=json.dumps(instruction, ensure_ascii=False, indent=2),
        )
    return _chat_json(
        client, model,
        [{"role": "system", "content": system},
         {"role": "user", "content": user}],
        temperature=temperature,
        schema=V2_INSTRUCTION_SCHEMA if is_v2 else None,
    )


EDIT_SYSTEM_PROMPT = """你是机械 CAD 参数化编辑助手。给你「当前建模指令 JSON」和用户的修改要求，
输出增量编辑 ops（只输出 JSON：{"ops":[...]}，禁止解释文字与 markdown 围栏）。
可用 op：
- {"op":"set","path":"base_feature.depth|base_feature.plane|name|drawing.material|drawing.drawing_no|drawing.mode","value":...}
- {"op":"set_profile","w":..,"h":..,"x":..,"y":..}（仅 rect 轮廓）
- {"op":"set_hole","index":i,"pos":[x,y],"spec":"M8","fit":"medium"} / add_hole / remove_hole
- {"op":"set_fillet","index":i,"radius":..} / add_fillet / remove_fillet（radius 必须 GB/T 6403.4 表 1 系列值）
- {"op":"set_cut","index":i,"profile":{...},"through_all":true,"depth":..} / add_cut / remove_cut

若当前指令 version 是 "2.0"（features 特征树），改用 v2 op（按特征 id 定位）：
- {"op":"set_feature","id":"F1","values":{"depth":12}}  # 也可平铺字段
    extrude: depth/start_offset/draft_angle/merge/profile/tilt_angle/tilt_axis
    cut:     through/depth/profile/start_offset/draft_angle
    hole:    type/diameter/spec/fit/positions/through/depth/cb_diameter/cb_depth/
             cs_diameter/cs_angle/cosmetic_thread/thread_diameter
    fillet:  radius/target        chamfer: distance/angle/target
    pattern: count/spacing/source/direction/center/angle
    revolve: profile/axis/angle   sphere: center/diameter
- {"op":"set_profile","id":"F2","w":80,"h":50}（仅 rect）
- {"op":"set_hole"|"set_chamfer"|"set_pattern"|"set_revolve"|"set_sphere","id":"..",...}
- {"op":"add_feature","feature":{"id":"H9","op":"hole",...}} / {"op":"remove_feature","id":"C2"}
v2 指令不要用 add_hole/add_cut/set_cut 等 v1 op。
注意：孔 spec 必须 GB/T 5277 表内；只改用户要求的字段，不要顺手改别的。
"""


def edit_instruction(current_instr: dict, text: str) -> dict:
    """当前指令 + 自然语言修改要求 → 增量编辑 ops（{"ops":[...]}）（Wave 3 / C2）。"""
    key, base_url, model = _load_credentials()
    if not key:
        raise RuntimeError(
            "未配置 LLM API 密钥，无法自然语言编辑。请在 .env 配置（参考 .env.example），"
            "或改用 --ops 文件路径。"
        )
    data = fix_instruction(
        current_instr,
        system=EDIT_SYSTEM_PROMPT,
        user=("当前建模指令：\n"
              + json.dumps(current_instr, ensure_ascii=False, indent=2)
              + "\n\n修改要求：" + text),
        temperature=0.0,
    )
    if isinstance(data, list):
        data = {"ops": data}
    if not isinstance(data, dict) or "ops" not in data:
        raise ValueError("LLM 未返回 ops 数组")
    return data

