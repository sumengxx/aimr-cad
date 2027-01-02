<div align="center">

<img src="assets/aimr_icon_256.png" alt="aimr-cad 图标" width="112" height="112">

# aimr-cad

### 面向 AI Agent 的机械 CAD / CAE 工程插件（MCP）

*让 **DeepSeek DSH**、Antigravity、Claude Code、Codex、Cursor、Windsurf、Cherry Studio 直接拥有严谨的机械工程大脑——防瞎猜读图审计、纯开源 OpenCASCADE 与受守卫 SolidWorks 双核建模、360° 联动防碰、零 COM 3D 剖切渲染（PNG / GLB / 3MF）、国标 A3 工程图（PDF + 8 图层 DXF）、5 工艺 DFM 与 3D 二阶 C3D10 有限元。**无需任何额外 AI API Key**。*

<p>
  <a href="https://sumengxx.github.io/aimr-cad/"><img src="https://img.shields.io/badge/%E5%9C%A8%E7%BA%BF%203D%20%E4%BA%A4%E4%BA%92%E8%AF%95%E7%8E%A9-%E7%82%B9%E5%87%BB%E7%9B%B4%E8%BE%BE-10b981?style=flat-square&logo=webgl&logoColor=white" alt="在线 3D 交互试玩"></a>
  <a href="https://github.com/sumengxx/aimr-cad/actions/workflows/plugin-ci.yml"><img src="https://github.com/sumengxx/aimr-cad/actions/workflows/plugin-ci.yml/badge.svg" alt="Plugin CI"></a>
  <a href="https://github.com/sumengxx/aimr-cad/releases/latest"><img src="https://img.shields.io/badge/Release-v1.9.0-0f6a52.svg" alt="Release v1.9.0"></a>
  <a href="#-mcp-配置档与工具总览"><img src="https://img.shields.io/badge/MCP-43%20Tools%20%C2%B7%2010%20Resources-2563eb.svg" alt="MCP 43 Tools"></a>
  <a href="requirements-plugin.txt"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB.svg" alt="Python 3.11+"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPLv3-blue.svg" alt="License: GPL v3"></a>
</p>

<p>
  <b><a href="https://sumengxx.github.io/aimr-cad/">🚀 在线 3D 交互演示（免安装直接玩）</a></b> ·
  <a href="README.md">English</a> ·
  <b>简体中文</b> ·
  <a href="#-实测三维与工程图成果">实拍成果</a> ·
  <a href="#-快速安装">一键安装</a> ·
  <a href="#-装完-10-秒试玩">10 秒试玩</a> ·
  <a href="#-核心架构">架构原理</a>
</p>

</div>

---

## ✨ 实测三维与工程图成果

> **👉 [点击进入浏览器在线 3D 交互试玩页（`sumengxx.github.io/aimr-cad`）](https://sumengxx.github.io/aimr-cad/)** —— **无需安装任何软件**，直接在浏览器里 360° 拖动、拉爆炸图、实时 X/Y/Z 剖切、播放 52 件直线滑台 / 33 件高压齿轮泵 / 40 件曲柄冲床联动动画，并实时体验 **3D WebGL C3D10 有限元应力云图与动态变形脉动**！

*以下所有三维剖切图、多材料有限元云图、壁厚热力图与国标 A3 工程图均由 `aimr-cad` 内置跨平台零 COM 引擎直接从已验收 `.STEP` 实体生成——**无需启动 SolidWorks**。*

| 49 实例单级直齿圆柱齿轮工业减速器（`Y=0` 齿轮啮合纵剖） | 自动生成的 GB/T 14689 A3 装配总图（矢量 PDF + 8 图层 DXF） |
| :---: | :---: |
| ![49 实例工业减速器 3D 剖切图](assets/showcase/industrial_gearbox_49inst_y0_cutaway.png) | ![49 实例工业减速器 A3 装配图](assets/showcase/industrial_gearbox_49inst_a3_drawing.png) |
| **`255 × 208 × 170.15 mm` · 49 个实体 · `100,829` 条 STEP 实体 · 360° 2:1 齿轮联动 0 干涉** | **自动按同件合并 15 行 GB/T 10609.2 明细栏（共 49 件 · `14.876 kg`）· `15/15` 爆炸图球标全覆盖** |

### 三大旗舰工业机械系统三部曲 *（54 类零件 · 125 实例 · 全链路纯开源零 COM · 0 干涉）*

| #1 `AIMR-CSP15` 15 kN 曲柄滑块冲床（40 件 · `X=0` 剖切） | #2 `AIMR-HGP16` 16 MPa 外啮合齿轮泵（33 件 · `Z=12.1` 啮合剖切） |
| :---: | :---: |
| ![AIMR-CSP15 40实例曲柄冲床3D剖切](assets/showcase/trilogy_csp15_press_40inst_cutaway.png) | ![AIMR-HGP16 33实例高压齿轮泵3D剖切](assets/showcase/trilogy_hgp16_pump_33inst_cutaway.png) |
| **40 实例（`46.27 kg`）· `import_step` 模具型腔 · 3D 空间弯管 · 360° 冲程 0 干涉** | **33 实例（`8.23 kg`）· 1:1 反向渐开线啮合 `11/11` 零干涉 · 3D 螺旋溢流阀与双管路** |

| #3 `AIMR-LMS200` 双导轨 1610 精密直线滑台（52 件 · `Y=0` 纵剖） | 纯开源 C3D10 热液耦合可视化 FEA（`16 MPa 内压 + ΔT=+60°C`） |
| :---: | :---: |
| ![AIMR-LMS200 52实例精密直线滑台3D纵剖](assets/showcase/trilogy_lms200_stage_52inst_cutaway.png) | ![AIMR-HGP16 C3D10热液耦合可视化有限元云图](assets/showcase/trilogy_hgp16_c3d10_thermohydraulic_fea.png) |
| **52 实例（`7.00 kg`）· 12 圈真实螺旋滚道 · `140 mm` / 14 转螺旋联动 0 干涉** | **4 螺栓孔壁 `fixed_bores` 约束 + 腔体液压 + 热弹耦合 · `HT250→45_QT`（`SF=1.12`）· 0 负雅可比** |

### `v1.9.0` 全新实测成果 *（16 类传动标准件 · STEP AP242 语义 PMI / 形位公差 · B-Rep 惯性张量 / URDF & MuJoCo · 交互式 3D WebGL FEA）*

| 16 类传动标准件族（斜齿轮 · 90° 锥齿轮 · 同步带轮 · 梅花联轴器） | STEP AP242 语义 PMI & ISO 1101 / GB/T 1182 形位公差标注图 |
| :---: | :---: |
| ![16类传动标准件族3D实测](assets/showcase/v190_drivetrain_cots_quartet_3d.png) | ![STEP AP242语义PMI形位公差标注图](assets/showcase/v190_step_ap242_pmi_gdt_sheet.png) |
| **水密单实体（`bodies=1` · `0` 警告）· `C1` 平滑螺旋放样斜齿轮 / 锥齿轮 / HTD-5M 带轮 / 梅花 & 凸缘联轴器** | **自动绑定真实 B-rep 基准与特征面 · ISO 1101 规则硬校验 + MMC 补偿公差 + AP242 `.step` + CMM 检测计划** |

### `v1.8.0` 核心实测成果 *（多材料共形装配 FEA · 3D 射线壁厚热力图 · 零字体 3D 刻字凸字 · 四面带释放槽钣金盒）*

| 多材料共形绑定装配体热弹 FEA（`40Cr` 钢 + `6061` 铝，`ΔT=+100°C`） | 3D 射线全表面壁厚热力图（`1.0 mm` 危险薄底红绿灯告警） |
| :---: | :---: |
| ![多材料装配体C3D10热弹有限元云图](assets/showcase/v180_multimaterial_assembly_fea_thermal.png) | ![3D射线全表面壁厚热力图](assets/showcase/v180_wall_thickness_heatmap_3d.png) |
| **`occ.fragment` 共享节点 $C^0$ 绑定 · `0.75 s` · 残差 `2.5e-15` · 精准识别 `6061` 主控薄弱件** | **OCC 逐面严格外法向校验 · 精准标红 `1.00 mm` 薄底（超标面积 `22.4%`）** |

| 零字体依赖 3D 矢量刻字与浮雕凸字（`op: "engrave_text"`） | 四面折弯钣金盒体与 1:1 十字形展开 DXF（`box_flanges`） |
| :---: | :---: |
| ![零字体3D矢量刻字与凸字铭牌](assets/showcase/v180_engrave_text_nameplate_3d.png) | ![四面折弯带释放槽钣金盒体](assets/showcase/v180_sheet_metal_4sided_box_3d.png) |
| **水密单实体（`bodies=1`）· 阴刻 `AIMR-V1.8` + 阳刻凸起 `DN25 PN16`** | **精确 `100×80×25 mm` · 四面圆柱折弯 · `0.5 mm` 激光焊缝 + 4 处圆形止裂释放孔** |

<details>
<summary><b>查看更多实测 3D 剖切作品（24 实例止回阀总成 · 14 筋离心泵吸入盖 · 斜口铸铝阀体）</b></summary>

<br>

| 11 种 / 24 实例止回阀装配体（`Y=0` 剖切） | 6 视图离心泵吸入盖（14 条放射筋 + `8°` 切向斜口） |
| :---: | :---: |
| ![止回阀 24 实例 3D 剖切图](assets/showcase/feed_check_valve_24inst_preview_3d.png) | ![离心泵吸入盖 3D 剖切图](assets/showcase/suction_end_housing_preview_3d.png) |
| **`264 × 206 × 383 mm` · 24 个实体 · 0 干涉 · GB/T 4457.5 交替剖面线** | **`333.3 × 335.3 × 100.5 mm` · SolidWorks/OCC 体积差 `0.0014%` · `16/16` 项全绿** |

![斜口铸铝阀体 Z=0 流道剖切图](assets/showcase/valve_body_cast_preview_3d.png)
*斜口铸铝阀体（`208 × 94.64 × 148 mm`，`Z=0` 内流道剖切预览）*

</details>

---

## 🎯 为什么需要 `aimr-cad`？

通用多模态 AI 直接写 CAD 脚本往往在真实机械任务中频频翻车：看大图漏细节、遇缺尺寸直接靠像素瞎猜、API 不报错就宣称建模成功、装配体全锁成 `Fixed` 丢掉配合树、或者直接把 SolidWorks 搞崩。

`aimr-cad` 把一线机械防踩坑规则与双核 CAD/CAE 引擎打包成标准 MCP 插件，直接装进你正在用的 AI 客户端：

| 裸 AI 做机械 CAD 的常见痛点 | `aimr-cad` 的工程级解法 |
| :--- | :--- |
| 密集多件图纸漏读细节、缺失尺寸靠瞎猜 | 强制分块放大裁切（`cad_crop_drawing_region`）+ 有理数尺寸链闭合预检，存在未确认关键尺寸直接阻断建模 |
| 接口没报错就当做对，实际漏切、孔深不对 | 独立 B-rep 实测（外形、圆柱孔组、3D 射线材料区间、体积、螺纹）+ 原生件只读重开 SHA-256 哈希核验 |
| 装配体把零件全锁死成 `Fixed`、忽略运动干涉 | 仅固定基准件并保留真实可编辑配合 + 精确 3D 布尔静态/360° 联动动态防碰（支持最高 **128** 实例） |
| 只能在 Windows 跑脆弱 COM，缺出图与仿真 | **34 个跨平台零 COM 工具**（OpenCASCADE 建模 + `engrave_text` 3D 刻字凸字 + 四面钣金盒体展开 + `import_step` 混合毛坯/模具型腔 + 空间多弯空心管、**16 类国标/ISO 传动标准件**、**STEP 自动特征识别与多体拆解**、**STEP AP242 语义 PMI / 形位公差与 CMM 计划**、**精确 B-rep 3×3 惯性张量与 ROS URDF / MuJoCo 导出**、**3D 射线壁厚热力图**、**ISO 6336 齿轮/ISO 281 轴承/Goodman 疲劳/弹簧计算**、3D 剖切/GLB/3MF、零 CDN 交互式 3D HTML 浏览器与 **3D WebGL 有限元动态变形云图**、3D STEP 差异对比、ISO 286/VDI 2230、B-rep CNC 成本核算、5 工艺 DFM、国标 A3 PDF/DXF、**单件与多材料装配体共形 C3D10 有限元**、3D SIMP 拓扑优化）**+ 9 个受守卫 SolidWorks 原生工具**（含原地改参/补圆角 `solidworks_edit_part`） |

---

## ⚡ 快速安装

原生支持 **DeepSeek Harness (`DSH` / `dsh-desktop`)** · **Antigravity** · **Claude Code** · **Codex** · **Cursor** · **Windsurf** · **Cherry Studio** —— **100% 本地运行，复用你当前 AI 模型/DeepSeek API，无需任何额外中转 Key**。

### 方式 1 · 一行终端命令自动装好 *（推荐，国内支持清华镜像加速）*

**Windows（PowerShell 5.1 / 7+）：**
```powershell
# 🇨🇳 DeepSeek Harness (DSH / dsh-desktop) 一键接入 + 清华 PyPI 镜像加速（自动写 cordis.patch.yml 并拷贝全部技能）
$env:AIMR_TARGET="dsh"; $env:AIMR_PIP_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# 默认安装到 Antigravity
irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# 切换其他客户端：dsh | codex | claude | cursor（同时绑定当前工程目录为安全工作区）
$env:AIMR_TARGET="claude"; $env:AIMR_WORKSPACE_DIR="$PWD"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# 一键增量升级（自动保留原有工作区配置）
$env:AIMR_UPGRADE="1"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
```

**macOS / Linux（Bash）：**
```bash
# 🇨🇳 DeepSeek Harness (DSH) 一键接入 + 清华 PyPI 镜像加速
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target dsh --pip-index-url https://pypi.tuna.tsinghua.edu.cn/simple

# 默认安装到 Antigravity
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash

# 切换其他客户端：dsh | codex | claude | cursor
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target claude --workspace-dir "$PWD"

# 一键增量升级（自动保留原有工作区配置）
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --upgrade
```

> **DeepSeek DSH 说明**：`--target dsh` 会自动将 3 套机械技能写入 `~/.dsh/skills/`、7 条防瞎猜红线写入 `~/.dsh/AIMR_CAD_RULES.md`，并以可幂等更新且自动备份 `.bak` 的方式把 `@deepseek-ai/dsh-mcp-client`（`transport: stdio`）安全合并进 `~/.dsh/cordis.patch.yml`（及已存在的 `profiles/desktop`、`profiles/web`）。重启 `dsh` / `dsh-desktop` 或执行 `dsh --dump-config` 即可生效！

### 方式 2 · 零敲命令，直接发一句话给你的 AI（DSH / Antigravity / Claude 等）自己装

> 请帮我自动安装 `https://github.com/sumengxx/aimr-cad` 机械 CAD 插件：根据当前系统运行官方一键安装脚本（Windows PowerShell 运行 `install.ps1`，macOS/Linux 运行 `install.sh`），目标客户端选当前正在使用的 AI 客户端（`dsh` / `antigravity` / `codex` / `claude` / `cursor`），国内环境可加清华源 `https://pypi.tuna.tsinghua.edu.cn/simple`，使用 `--profile full`，并完成环境体检与 MCP 冒烟验证。

<details>
<summary><b>方式 3 · 手动克隆、自定义注册 & Cherry Studio / Cline 通用 MCP 配置</b></summary>

```bash
git clone https://github.com/sumengxx/aimr-cad.git
cd aimr-cad
python -m venv .venv

# Windows (PowerShell，国内可加 -i https://pypi.tuna.tsinghua.edu.cn/simple)
.\.venv\Scripts\python.exe -m pip install -r requirements-plugin.txt
# macOS / Linux
./.venv/bin/python -m pip install -r requirements-plugin.txt

# 1. 环境体检
python -B -X utf8 tools/install_agent_plugin.py --check

# 2. 注册到指定 AI 客户端
python -B -X utf8 tools/install_agent_plugin.py --target dsh --profile full --write-dsh-config
python -B -X utf8 tools/install_agent_plugin.py --target antigravity --profile full
python -B -X utf8 tools/install_agent_plugin.py --target codex --profile full --write-codex-config
python -B -X utf8 tools/install_agent_plugin.py --target claude --profile full --workspace-dir /path/to/your-project
python -B -X utf8 tools/install_agent_plugin.py --target cursor --profile full --workspace-dir /path/to/your-project

# 3. Cherry Studio / Cline / 任何支持 stdio MCP 的 DeepSeek 客户端：一键打印即粘即用的 JSON / YAML 配置
python -B -X utf8 tools/install_agent_plugin.py --target print --profile full
```

在 **Cherry Studio（搭配 DeepSeek API）** 中：打开「设置 → MCP 服务器 → 添加服务器 → 类型选 STDIO」，直接填入上面 `--target print` 输出的 `command`、`args` 与 `env`（`PYTHONUTF8=1`、`AIMR_OFFLINE=1`）即可在对话中直接调用全部 43 个机械 CAD/CAE 工具。

</details>

---

## 🚀 装完 10 秒试玩

装完插件后，直接把下面任意一句复制发给你的 AI 即可跑出真实 3D 模型与图档：

1. **10 秒生成可 3D 打印渐开线齿轮 *（Windows / macOS / Linux 通用，零 SolidWorks）***
   > 用 `aimr-cad` 生成一个国标 GB/T 1357 模数 2、20 齿、齿宽 16 mm、内孔 Ø14 带键槽的渐开线直齿轮 `.STEP`，再用 `occ_render_step_preview` 输出带 `Y=0` 剖切的 3D 渲染预览图、交互 `.glb` 和可直接切片 3D 打印的 `.3mf`。

2. **跨平台工程全闭环 *（建模 + DFM + 国标 A3 图纸 + 10 MPa 内腔液压有限元）***
   > 用 `aimr-cad` 建一个外径 Ø50、内孔 Ø30、高 50 mm 的 45 号钢厚壁受压套筒，执行独立 B-rep 验收、CNC 可制造性 DFM 审查、导出国标 A3 工程图（PDF + 8 图层 DXF），并对内腔施加 10 MPa 液压跑 3D C3D10 有限元校核安全系数。

3. **受守卫 SolidWorks 读图重建 / 原地在位补圆角 *（Windows + SolidWorks）***
   > 对图纸 `./drawing.png` 先做分块放大裁切与防瞎猜尺寸闭合审计，再重建可编辑 SolidWorks 原生 `.SLDPRT` 并完成独立 B-rep 与只读重开验收（或对已有 `.SLDPRT` 用 `solidworks_edit_part` 先只读体检锐边清单，再安全补齐 R3 圆角并同步导出 `.STEP`）。

---

## 🏭 工业级实测基准

100% 通过 `aimr-cad v1.6.1` 纯开源 MCP 工具端到端实测一台 **单级直齿圆柱齿轮工业减速器**（$i = 2:1$，$m = 3.0\text{ mm}$，$z_1 = 18 / z_2 = 36$，工作中心距 $a = 81.20\text{ mm}$ 含 GB/T 10095 齿侧隙）：

| 验证环节 | 调用的 MCP 工具 | 真实实测数据 |
| :--- | :--- | :--- |
| **15 种独立件（7 自制 + 8 国标 COTS）** | `occ_build_part` + `generate_cots_standard_part` + `occ_measure_and_accept_step` | `15/15` 单实体独立 B-rep 验收通过、0 警告（渐开线齿轮 `20,076` & `39,732` 条 STEP 实体） |
| **49 实例精确 3D 布尔防碰** | `occ_assemble_and_check_clash` | 首轮精准抓出中间 M8 法兰螺栓侵入箱壁 **`2.50 mm`** 的真实扳手干涉 → 增设螺栓凸耳后复验：**静态 0 干涉**、分型面 `0.05 mm` 密封隙、6/6 组 M8 螺纹副自动合规识别 |
| **360° 齿轮 2:1 联动啮合扫掠** | `occ_assemble_and_check_clash` (`coupled_drives`, `ratio=-0.5`) | 覆盖 5 组不同齿廓相位：**`11/11` 工位 `CLEARANCE_OK`**（总计 `100,829` 条 STEP 实体，总重 `14.875 kg`） |
| **3D 二阶 C3D10 静力学 + 模态 FEA** | `run_fea_c3d10`（`40Cr` 输出轴 & `HT250` 下箱体） | **输出轴**：`SF = 4.97`（P99.5 应力 `158.1 MPa`，一阶频率 `758.9 Hz`，平衡误差 `8.77e-13`，`0.45 s`）；**下箱体（`4.0 MPa` 轴承孔 `radial_bore` 压载）**：积分合力 `-9,817.6 N` 与理论解析解 5 位有效数字精确吻合，`SF = 15.57`，平衡误差 `3.75e-14`（`1.70 s`） |
| **国标 A3 装配图 + 工厂交付 ZIP** | `render_gb_drawing` + `dfm_audit_part` + `build_factory_release_pack` | 自动合并 15 行 BOM（49 件）+ `15/15` 爆炸图球标 + 8 图层 DXF + 诚实 DFM 门禁 + 18 文件 SHA-256 独立验包 ZIP |

---

## 🧠 核心架构

```mermaid
flowchart LR
    A["工程图 / 需求描述\n(PNG · PDF · DXF · 文本)"] --> B["防瞎猜读图审计\n分块放大裁切 + 有理数尺寸闭合"]
    B --> C{"双核 CAD 引擎"}
    C -->|"跨平台零 COM"| D["OpenCASCADE / Gmsh\n(STEP · B-Rep · 标准件 · 128件装配)"]
    C -->|"Windows + SolidWorks"| E["受守卫原生 SolidWorks\n(单PID守卫 · 只读重开 · 在位改参)"]
    D --> F["独立工程验收\nB-Rep 计量 · 射线区间 · 360° 防碰"]
    E --> F
    F --> G["工厂级交付产物\n3D 剖切 PNG/GLB/3MF · A3 PDF/DXF · DFM · C3D10 FEA · SHA-256 ZIP"]
```

### 经验层（`plugin/`）
- **7 条常驻机械工程红线**（[plugin/rules/AGENTS.md](plugin/rules/AGENTS.md)）：禁止静默猜尺寸、大图先裁切再下结论、独立 B-rep 验收不自证、装配体必须可编辑不锁死 `Fixed`、诚实声明材料/公差来源、原生 COM 守卫防崩与目录隔离。
- **3 套渐进式技能 + 13 篇实测造型与工程手册（`S3–S15`）**：
  - [`cad-drawing-reconstruction`](plugin/skills/cad-drawing-reconstruction/SKILL.md) — v3 重建契约、R1–R12 踩坑手册、双面铸盖、多壁厚壳筋、空间弯管、变截面放样、斜口阀体、螺旋弹簧/三维螺纹/阶梯轴、六面箱体与离心泵螺旋蜗壳。
  - [`cad-editable-assembly`](plugin/skills/cad-editable-assembly/SKILL.md) — 单图多件装配、齿轮联动扫掠与偏心滑块三元子泵 360° 动态防碰。
  - [`cad-gb-standards-and-verify`](plugin/skills/cad-gb-standards-and-verify/SKILL.md) — 多折弯钣金展开 DXF、带拔模注塑/压铸件与 3D 射线开模倒扣审计、C3D10 有限元 + 3D SIMP 拓扑减重闭环。

### MCP 配置档与工具总览

| 启动模式 | 服务名 | 能力范围 | 运行平台 |
| :--- | :--- | :--- | :--- |
| `--profile full` *（推荐）* | `aimr-cad-plugin` `1.9.0` | **43 个工具 · 10 个资源 · 5 个提示模板**（全套零 COM OpenCASCADE/CAE + 受守卫 SolidWorks 原生工具） | Windows / macOS / Linux *（SolidWorks 原生步限 Windows）* |
| `--profile open` *（默认）* | `ai-modeling-robot` `2.0.0` | **34 个纯开源零 COM 工具 · 5 个资源 · 3 个提示模板** | Windows / macOS / Linux |
| `--profile solidworks` | `aimr-solidworks-agent` | **9 个原生受守卫工具 · 5 个资源 · 2 个提示模板**（图纸裁切、防瞎猜预检、单 PID 建模、原地改参补圆角、可编辑装配） | Windows + SolidWorks 2020–2025 |

<details>
<summary><b>展开查看全部 43 个 MCP 工具清单</b></summary>

#### 跨平台零 COM 内核（34 工具）
- **参数化建模、3D 刻字、四面钣金盒、16 类传动标准件与 STEP 自动特征识别**：`occ_validate_and_autofix`、`occ_build_part`（拉伸/回转/放样 `loft`/空间多弯空心管扫掠 `sweep` & `cut_sweep`/抽壳/拔模/螺旋/非对称倒角/**`engrave_text`** 零字体依赖 3D 刻字凸字/**`sheet_metal_base`** 多折弯与四面 **`box_flanges`** 带释放槽盒体 + 1:1 十字展开 DXF/**`import_step`** 毛坯二次机加与一键模具型腔）、`recognize_step_features`（外部 STEP 自动特征识别：沉头/锪锥孔、PCD 螺栓圆周阵列、阶梯轴尺寸表、多体接触矩阵与独立 STEP 拆解）、`occ_inspect_step_topology`、`occ_direct_edit_step`、`import_external_step`、`generate_cots_standard_part`（**16 类国标/ISO 标准件**：紧固件、轴承、直齿轮 + 新增 **斜齿轮 `helical_gear`**、**90° 锥齿轮 `bevel_gear`**、**GT2/3M/5M/8M 同步带轮 `timing_pulley`**、**梅花与刚性凸缘联轴器 `shaft_coupling`**）
- **独立计量、质量惯性/URDF、STEP AP242 PMI、3D 壁厚热力图、3D 差异对比与离线 HTML**：`occ_measure_and_accept_step`、**`analyze_mass_properties_and_urdf`**（精确 OpenCASCADE 体积/质心/表面积/3×3 惯性张量/主惯矩/主轴四元数、多材料平行轴定理聚合与即贴即用的 **ROS URDF / MuJoCo MJCF** XML）、**`annotate_step_pmi_gdt`**（STEP AP242 语义 PMI 嵌入、ISO 1101 / GB/T 1182 规则校验与 MMC 实效边界计算、CMM 三坐标检测计划 JSON 与 3D PMI 标注图 PNG）、`analyze_wall_thickness`（3D 射线全表面壁厚扫描、Top-5 最薄热点坐标与 2×2 红绿灯壁厚热力图 PNG）、`occ_compare_steps`（3D CAD 版 Git Diff：精确布尔增减体积、IoU、双向表面 Hausdorff 偏差与红/绿/灰四视图 PNG）、`occ_slice_section`、`occ_render_step_preview`（像素级 Z-Buffer + GB/T 4457.5 交替剖面线 3D 剖切 PNG + `.glb` + `.3mf`）、`export_interactive_3d_html`（单文件 100% 离线零 CDN WebGL 浏览器，支持 X/Y/Z 实时剖切、爆炸图与 6-DOF 机构动画播放）、`occ_build_and_audit_reconstruction`
- **多件装配与机构运动**：`occ_assemble_and_check_clash`（支持最高 128 实例、多轴配合、螺纹自动分类、螺旋副与齿轮联动 360° 扫掠、精确 `min_clearance_mm`）、`solve_mechanism_gcs`、`build_mechanism_simulation`
- **国标工程图、DFM、CNC 成本、传动/疲劳/公差计算、交互式 3D WebGL 有限元与打包**：`vector_read_drawing`、`render_gb_drawing`（GB/T 14689 A3 矢量 PDF + 8 图层 AutoCAD DXF，自动合行 BOM + 28 项球标）、`dfm_audit_part`（5 大工业工艺规则库 + 别名兼容）、`estimate_cnc_manufacturing`（基于真实 B-rep 的车削/3 轴/5 轴分类、非块料工艺推荐、毛坯与 BTF、工时、1/10/100/1000 阶梯规划成本与 DFC 降本建议）、`analyze_tolerance_and_joint`（ISO 286 孔轴配合、极值/RSS/10 万次蒙特卡洛公差叠加与 VDI 2230 螺栓联接校核）、`analyze_drivetrain_and_fatigue`（ISO 6336 齿轮接触/弯曲强度、ISO 281 轴承 $L_{10h}$ 寿命、Marin/Neuber/Goodman/Basquin 疲劳寿命与螺旋压缩弹簧计算）、`run_fea_c3d10` & `run_assembly_fea_c3d10`（单件及 2~12 件多材料共形绑定装配体静力学/模态/热弹/扭矩/内压/`fixed_bores` + 2 级收敛 + 应力云图 PNG + 新增 **`render_interactive_html=true` 零 CDN 交互式 3D WebGL 有限元应力与实时变形脉动浏览器**）、`list_topology_presets`、`run_topology_optimization_3d`（3D SIMP）、`build_factory_release_pack`
- **国标知识库与兼容接口**：`check_instruction`、`build_part`、`edit_model`、`ask_gb`

#### 受守卫 SolidWorks 原生套件（9 工具）
- `cad_crop_drawing_region`、`solidworks_init_reconstruction_draft`、`solidworks_preflight_reconstruction`、`solidworks_get_native_host`、`solidworks_build_reconstruction`（支持 `async_mode`）、`solidworks_read_reconstruction_result`、`solidworks_edit_part`（`preflight` / `inspect` / `apply` / `status` + `async_mode` 在位改孔深/改尺寸/补圆角倒角）、`solidworks_assemble_editable`、`solidworks_reconstruction_guide`

</details>

---

## 🔒 安全、隐私与持续集成

- **100% 本地优先、零遥测**：所有建模、仿真与出图均在本地完成，不上传图纸也不发送任何遥测数据。
- **严格沙箱边界**：所有文件接口均拒绝 `..` 路径穿越、符号链接逃逸、Windows 保留设备名及敏感凭证文件（`.env`、`settings.bin`、`*.key`、`*.pem` 等）。
- **受守卫 SolidWorks COM**：单 PID 宿主机体检、隔离工作进程围栏（`--_assembly-worker`、`--_edit-worker`）、`preflight_sha256` 哈希绑定与强制只读重开验收。
- **Ubuntu + Windows 双平台 CI**：每次发布自动运行双平台零 COM 回归测试与 MCP 实机冒烟校验（[plugin-ci.yml](.github/workflows/plugin-ci.yml) & [ci.yml](.github/workflows/ci.yml)）。

<details>
<summary><b>环境变量清单 & 可选本地桌面工作台（v4.8.0）</b></summary>

| 环境变量 | 作用 |
| :--- | :--- |
| `AIMR_USER_WORKSPACE` | 授权用户工程目录，用于外部图纸读取、裁切、草稿与 CAD 产物隔离输出。 |
| `AIMR_OFFLINE=1` | 强制完全离线运行，禁用联网更新检查。 |
| `AIMR_SW_TLB` | 可选：显式指定 SolidWorks `sldworks.tlb` 路径（默认自动发现 2020–2025）。 |
| `AIMR_SW_TEMPLATE_DIR` | 可选：显式指定 SolidWorks 模板目录。 |
| `AIMR_WEB_PORT` | 可选：本地可视化桌面工作台回环端口（仅绑定 `127.0.0.1`，默认 `8621`）。 |

**可选独立桌面工作台（`v4.8.0`）**：仓库同时完整保留了纯本地零 CDN WebGL 可视化桌面工作台（支持实时剖切、面边交互建模、3D 干涉高亮、6 自由度机构动画、3D SIMP 拓扑优化与本地 **Ollama** / **LM Studio** 自动发现），详见 **[README_WORKBENCH.md](README_WORKBENCH.md)**。

```powershell
py -3.13 -m pip install -r requirements-workbench.txt
py -3.13 tools/desktop_shell.py   # 或 py -3.13 run_web.py
```

</details>

---

## 🗺️ 路线图

- [x] 双核 MCP 引擎（`43` 工具 · `10` 资源 · `5` 模板）原生适配 DeepSeek DSH / Antigravity / Claude Code / Codex / Cursor / Windsurf / Cherry Studio
- [x] 跨平台零 COM 3D 剖切渲染（`PNG` + `.glb` + `.3mf`）、单文件离线 WebGL 3D 交互浏览器（`.html`）与纯开源防瞎猜重建审计闭环
- [x] 受守卫 SolidWorks 在位改参与圆角/倒角收尾（`solidworks_edit_part`）
- [x] 128 实例多件装配、360° 齿轮联动防碰与自动合行 GB/T A3 装配图
- [x] 单件与**多材料共形绑定装配体 C3D10 有限元**（含 **`render_interactive_html=true` 交互式 3D WebGL 应力与动态变形浏览器**）、3D 壁厚热力图（`analyze_wall_thickness`）、ISO 6336/ISO 281/Goodman/弹簧计算（`analyze_drivetrain_and_fatigue`）、外部 STEP 自动特征识别与多体拆解（`recognize_step_features`）、零字体 3D 刻字凸字（`engrave_text`）与四面钣金盒体展开（`box_flanges`）
- [x] 扩展 **16 类工业传动标准件族**（`helical_gear` 斜齿轮、`bevel_gear` 90° 锥齿轮、`timing_pulley` GT2/3M/5M/8M 同步带轮、`shaft_coupling` 梅花与刚性凸缘联轴器）
- [x] **STEP AP242 语义 PMI / ISO 1101 形位公差标注导出**（`annotate_step_pmi_gdt`：AP242 `.step` + CMM 检测计划 + 3D 标注图）与 **精确 B-rep 3×3 惯性张量 / ROS URDF & MuJoCo MJCF 导出**（`analyze_mass_properties_and_urdf`）

---

## 📚 文档索引与开源协议

- [English README (README.md)](README.md) · [插件详细上手手册 (plugin/README.md)](plugin/README.md)
- [SolidWorks Agent 契约与验收规范 (docs/SolidWorks Agent 插件.md)](docs/SolidWorks%20Agent%20插件.md) · [通用读图重建协议 (docs/工程图通用重建协议.md)](docs/工程图通用重建协议.md)
- [版本变更日志 (CHANGELOG.md)](CHANGELOG.md) · [贡献指南 (CONTRIBUTING.md)](CONTRIBUTING.md) · [安全说明 (SECURITY.md)](SECURITY.md)
- 开源协议：**[GNU General Public License v3.0 (GPL-3.0)](LICENSE)**

---

<p align="center">
  如果 <b>aimr-cad</b> 帮你在机械建模、读图验收或课程/工程设计里省下大把时间，欢迎点一颗 ⭐ Star 支持我们！
</p>
