<p align="center">
  <img src="assets/aimr_icon_256.png" alt="AIMR Mechanical CAD Agent Plugin Icon" width="120" height="120">
</p>

# AI Modeling Robot (AIMR) · Mechanical CAD Plugin for AI Agents

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Agent Plugin](https://img.shields.io/badge/Agent%20Plugin-v1.6.0%20(MCP%2033%20Tools)-0f6a52.svg)](plugin/README.md)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](requirements-plugin.txt)
[![CAD Kernel](https://img.shields.io/badge/CAD%20Kernel-OpenCASCADE%20%2B%20SolidWorks%202020--2025-2563eb.svg)](#architecture--核心架构)

**Give any AI Agent (Antigravity, Codex, Claude Code, Cursor, Windsurf) a battle-tested mechanical CAD brain, anti-guess drawing audit, editable SolidWorks & OpenCASCADE modeling kernel, independent B-rep metrology, 3D shaded cutaway previews (PNG / GLB / 3MF), GB/T standards, DFM, production drawings, and 3D C3D10 FEA — with zero extra AI API keys.**

**把 AIMR 积累的机械读图防瞎猜门禁、国标规范、纯开源 OpenCASCADE 内核（含零 COM 3D 多视角/剖切渲染预览与 GLB/3MF 导出）与受守卫 SolidWorks 原生建模/可编辑装配/独立 B-rep 验收，封装成直接装进任意 AI Agent 的标准插件——无需单独配中转 API Key，不用切回独立桌面壳。**

---

## Verified 3D Showcase / 实测三维建模与剖切渲染成果

*All images below were rendered directly from verified `.STEP` B-rep solids by `aimr-cad`'s built-in cross-platform zero-COM 3D studio renderer (`occ_render_step_preview`, `sw_solver_calls = 0`).*

| 11-Part / 24-Instance Feed Check Valve Assembly (`Y=0` Cutaway) | 6-View Centrifugal Pump Suction Housing (14 Radial Ribs + `8°` Discharge) |
| :---: | :---: |
| ![Feed Check Valve 24-Instance 3D Cutaway](assets/showcase/feed_check_valve_24inst_preview_3d.png) | ![Centrifugal Pump Suction Housing 3D Cutaway](assets/showcase/suction_end_housing_preview_3d.png) |
| **`264 × 206 × 383 mm` · 24 bodies · `0` clashes · alternating GB/T 4457.5 hatching** | **`333.3 × 335.3 × 100.5 mm` · `0.0014%` SW/OCC volume parity · `16/16` checks passed** |

<details>
<summary><b>More Showcase: Oblique Cast Aluminium Valve Body (208 × 94.64 × 148 mm, Z=0 Flow-Passage Cutaway)</b></summary>

![Oblique Cast Aluminium Valve Body 3D Cutaway](assets/showcase/valve_body_cast_preview_3d.png)

</details>

---

## Why an AI Agent Plugin? / 为什么转向 Agent 插件

| Pain Point of Raw AI Agents in CAD | How `aimr-cad` Fixes It |
| :--- | :--- |
| Misses dense details on multi-part drawings or guesses unknown dimensions | Mandatory `cad_crop_drawing_region` zoom-crop + rational linear dimension closure (`drawing_audit`) + `AMBIGUOUS_DIMENSIONS` pre-CAD blocking |
| Writes brittle SolidWorks COM scripts that crash or leave dirty sessions | Single-PID live check, dual crash guards, shared lock, cryptographic `preflight_sha256` binding, async non-timeout worker, and clean end-session receipts |
| Claims "done" when CAD API returns no error, despite wrong hole depth or missing cuts | Independent B-rep metrology (`dims_mm`, cylinders, outside-envelope rays, analytical volume, sub-feature threads, edge blends) + read-only reopen SHA verification |
| Locks assembly components as `Fixed` and discards mates | `solidworks_assemble_editable` fixes base ONLY, preserves real coaxial/coincident mates, blocks double-fixed locks, and audits mate tree after reopen |
| Fails on macOS/Linux or without SolidWorks installed | Unified `--profile full` bundles **24 cross-platform zero-COM OpenCASCADE + 3D cutaway renderer (PNG/GLB/3MF) + zero-COM anti-guess reconstruction audit + B-rep section slicer + DFM + GB A3 PDF/DXF + COTS + 3D FEA + GCS + SIMP tools** alongside **9 guarded SolidWorks native tools** (incl. in-place guarded editing & fillet finishing `solidworks_edit_part`) |

---

## One-Click Auto-Install / 一键自动下载与接入

### Option A · Tell Your AI Agent to Install It (Zero Typing / 发给 AI 一句话自动装)

Copy and paste this message directly into **Antigravity / Codex / Claude Code / Cursor**:

> 请帮我自动安装 `https://github.com/sumengxx/aimr-cad` 机械 CAD 插件：根据当前系统运行官方一键安装脚本（Windows PowerShell 运行 `install.ps1`，macOS/Linux 运行 `install.sh`），目标客户端选当前正在使用的 AI 客户端（`antigravity` / `codex` / `claude` / `cursor`），使用 `--profile full`，并完成环境体检与 MCP 冒烟验证。

> *English prompt:* Please install the `https://github.com/sumengxx/aimr-cad` mechanical CAD plugin for me using its official one-line installer (`install.ps1` on Windows PowerShell or `install.sh` on macOS/Linux), targeting my current AI agent (`antigravity`, `codex`, `claude`, or `cursor`) with `--profile full`, and verify it passes the environment doctor and live MCP smoke test.

### Option B · One-Line Terminal Command / 一行终端命令自动下载、建环境、配客户端并自检

Automatically clones (or downloads a GitHub archive if `git` is not installed) into `~/.aimr-cad`, creates an isolated `.venv`, installs `requirements-plugin.txt`, registers the plugin & MCP config, and runs a live zero-COM MCP stdio smoke check.

**Windows (PowerShell 5.1 / 7+):**
```powershell
# Antigravity (default)
irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# Codex (auto-installs skills + safely backs up and merges ~/.codex/config.toml)
$env:AIMR_TARGET="codex"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# Cursor / Claude Code (binds your current folder as authorized CAD workspace)
$env:AIMR_TARGET="cursor"; $env:AIMR_WORKSPACE_DIR="$PWD"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
# (For Claude Code, set $env:AIMR_TARGET="claude")

# One-line incremental upgrade (preserves existing workspace_dir & refreshes skills/MCP)
$env:AIMR_UPGRADE="1"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
```

**macOS / Linux (Bash):**
```bash
# Antigravity (default)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash

# Codex (auto-installs skills + safely backs up and merges ~/.codex/config.toml)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target codex

# Claude Code / Cursor (binds your current folder as authorized CAD workspace)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target claude --workspace-dir "$PWD"

# One-line incremental upgrade (preserves existing workspace_dir)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --upgrade
```

### Option C · Manual Clone & Custom Setup / 手动克隆与自定义配置

```bash
git clone https://github.com/sumengxx/aimr-cad.git
cd aimr-cad
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\python.exe -m pip install -r requirements-plugin.txt

# macOS / Linux (Cross-Platform OpenCASCADE + DFM + FEA + GB Drawings)
./.venv/bin/python -m pip install -r requirements-plugin.txt

# 1. Environment doctor
python -B -X utf8 tools/install_agent_plugin.py --check

# 2. Register into your AI Agent (pass --workspace-dir <project> to isolate all 30 MCP tools)
python -B -X utf8 tools/install_agent_plugin.py --target antigravity --profile full
python -B -X utf8 tools/install_agent_plugin.py --target codex --profile full --write-codex-config
python -B -X utf8 tools/install_agent_plugin.py --target claude --profile full --workspace-dir /path/to/your-project
python -B -X utf8 tools/install_agent_plugin.py --target cursor --profile full --workspace-dir /path/to/your-project
python -B -X utf8 tools/install_agent_plugin.py --target print --profile full
```

Full plugin guide & starter prompts: **[plugin/README.md](plugin/README.md)** · Native SolidWorks contract & workflow: **[docs/SolidWorks Agent 插件.md](docs/SolidWorks%20Agent%20插件.md)**.

### Try It in 10 Seconds (Copy-Paste Right After Install / 装完直接复制这 3 句试玩)

- **1. Zero-SolidWorks 10-Second Demo (Works on Windows / macOS / Linux · 3D Print Ready):**
  > 用 `aimr-cad` 生成一个国标 GB/T 1357 模数 2、20 齿、齿宽 16 mm、内孔 Ø14 带键槽的渐开线直齿轮 `.STEP`，再用 `occ_render_step_preview` 输出带 `Y=0` 剖切的 3D 渲染预览图、交互 `.glb` 和可直接丢进切片软件 3D 打印的 `.3mf`。
  > *(English: Use `aimr-cad` to generate a GB/T 1357 module-2, 20-tooth, 16 mm face-width involute spur gear with a Ø14 keyed bore as `.STEP`, then run `occ_render_step_preview` to render a `Y=0` 3D cutaway PNG plus interactive `.glb` and 3D-printable `.3mf`.)*

- **2. Full Cross-Platform Engineering Loop (CAD + DFM + GB/T A3 Drawing + C3D10 Hydraulic FEA):**
  > 用 `aimr-cad` 建一个外径 Ø50、内孔 Ø30、高 50 mm 的 45 号钢厚壁受压套筒，执行独立 B-rep 验收、CNC 可制造性 DFM 审查、导出国标 A3 工程图（PDF + 8 图层 DXF），并对内腔施加 10 MPa 液压跑 3D C3D10 有限元校核安全系数。

- **3. Guarded SolidWorks Drawing Reconstruction or In-Place Fillet Finishing (Windows + SolidWorks):**
  > 对图纸 `./drawing.png` 先做网格/局部放大裁切与防瞎猜尺寸闭合审计，再重建可编辑 SolidWorks 原生 `.SLDPRT` 并完成独立 B-rep 与只读重开验收（或对已有 `.SLDPRT` 用 `solidworks_edit_part` 先只读体检锐边清单，再安全补齐 R3 圆角并同步导出 `.STEP`）。

---

## Architecture / 核心架构

### 1. Distilled Engineering Experience Layer (`plugin/`)
- **Always-On Engineering Red Lines** ([plugin/rules/AGENTS.md](plugin/rules/AGENTS.md)): 7 hard rules preventing silent guessing, uncropped "missing part" hallucinations, self-referential checks, Fixed-locked assemblies, and unverified material/tolerance promotion.
- **3 Progressive-Disclosure Agent Skills + 13 Verified Shape & Domain Playbooks (`S3–S15`)**:
  - [`cad-drawing-reconstruction`](plugin/skills/cad-drawing-reconstruction/SKILL.md) (v3 contract, R1–R12 pitfalls, rib/section rules + 8 shape playbooks: dual-sided cast lids, multi-thickness shells & ribs, swept elbows, 3D variable lofts, oblique valve bodies, helical springs/3D threads/GB 6403.5 shafts, 6-face cast enclosures, and centrifugal-pump spiral volute casings w/ subtractive `loft(mode="cut")` & `C1 + ChordLength` anti-Runge stability)
  - [`cad-editable-assembly`](plugin/skills/cad-editable-assembly/SKILL.md) (+ 2 assembly playbooks: single-sheet multi-part assemblies & coupled geared sweeps, and eccentric-slider ternary pumps with Cardan-circle 360° dynamic clash sweeps)
  - [`cad-gb-standards-and-verify`](plugin/skills/cad-gb-standards-and-verify/SKILL.md) (+ 3 engineering verification playbooks: alternating multi-bend sheet metal / bent-leg cutouts / `2.5t+R` DFM / 1:1 4-layer laser-cut DXF, drafted injection-molded/die-cast housings with uniform-wall shelling & 3D ray-occlusion die-lock undercut audits, and C3D10 static/modal FEA + 3D SIMP topology optimization closed-loop light-weighting)

### 2. Unified Dual-Core MCP Server (`tools/mcp_server.py`)

| Profile | Server Name | Capabilities | Platforms |
| :--- | :--- | :--- | :--- |
| `--profile full` *(Recommended)* | `aimr-cad-plugin` `1.6.0` | **33 tools · 10 resources · 5 prompts** (unified `--workspace-dir` across all 33 tools: all 24 zero-COM OpenCASCADE/CAE tools incl. 3D shaded multi-view & hatched cutaway preview + `.glb`/`.3mf` export `occ_render_step_preview`, cross-platform anti-guess reconstruction audit loop `occ_build_and_audit_reconstruction`, asymmetric chamfer, `loft`/`sweep`/`cut_sweep` pattern, lossless multi-body `occ_slice_section`, `helical` screw joint + exact 3D B-rep `min_clearance_mm`, zero-unpack assembly A3 drawings, 12 GB/ISO COTS & involute spur gear families, normal/internal hydraulic pressure C3D10 FEA & 3D SIMP + all 9 guarded SolidWorks & drawing-crop tools incl. transactional in-place part editing & fillet finishing `solidworks_edit_part`) | Windows / macOS / Linux *(SolidWorks native steps on Windows)* |
| `--profile open` *(Default)* | `ai-modeling-robot` `2.0.0` | **24 zero-COM tools · 5 resources · 3 prompts** (OpenCASCADE 3D CAD, zero-COM 3D shaded cutaway preview + `.glb`/`.3mf` export `occ_render_step_preview`, cross-platform anti-guess drawing audit + independent STEP reopen ray/B-rep verification `occ_build_and_audit_reconstruction`, arbitrary-plane B-rep section slicer `occ_slice_section`, direct B-rep face/edge edit, multi-part clash, 3D GCS mechanisms, 3D SIMP topology opt, vector DXF/PDF reader, GB/T 1800.2 A3 PDF+DXF drawings, 5-process DFM, COTS hardware, C3D10 FEA, factory pack) | Windows / macOS / Linux |
| `--profile solidworks` *(alias `--solidworks-agent`)* | `aimr-solidworks-agent` | **9 tools · 5 resources · 2 prompts** (`cad_crop_drawing_region`, `solidworks_init_reconstruction_draft`, `solidworks_preflight_reconstruction`, `solidworks_get_native_host`, `solidworks_build_reconstruction` w/ `async_mode`, `solidworks_read_reconstruction_result`, `solidworks_edit_part` w/ `preflight`/`inspect`/`apply`, `solidworks_assemble_editable`, `solidworks_reconstruction_guide`) | Windows + SolidWorks 2020–2025 *(offline tools cross-platform)* |

```bash
# Inspect tools/resources/prompts for any profile
python -B -X utf8 tools/mcp_server.py --profile full --list-tools

# Run zero-COM live stdio MCP protocol smoke verification
python -B -X utf8 tools/mcp_smoke_client.py
```

---

## Optional: Standalone Desktop Workbench (Legacy / Visual UI Mode)

AIMR also includes its complete open-source local Web/Desktop Workbench (`v4.8.0` — embedded zero-CDN WebGL 3D viewport with real-time sectioning, face/edge direct edit, 3D clash highlight, 6-DOF mechanism animation, 3D SIMP topology optimization, and local Ollama / LM Studio model discovery):

```powershell
# Install full workbench dependencies (includes FastAPI/Uvicorn)
py -3.13 -m pip install -r requirements-workbench.txt

# Launch local desktop workbench (http://127.0.0.1:8621)
py -3.13 tools/desktop_shell.py
# or: py -3.13 run_web.py
```

See **[README_WORKBENCH.md](README_WORKBENCH.md)** for full desktop workbench instructions and release installer details.

---

## Configuration, Security & Privacy / 安全与环境变量

| Environment Variable | Purpose |
| :--- | :--- |
| `AIMR_USER_WORKSPACE` | Authorized user project directory for external drawing reads, crops, drafts, and CAD deliverables (isolated from repository internals). |
| `AIMR_OFFLINE=1` | Disables network update checks for strict offline operation. |
| `AIMR_SW_TLB` | Optional explicit path to SolidWorks `sldworks.tlb` (auto-discovers SW 2020–2025 by default). |
| `AIMR_SW_TEMPLATE_DIR` | Optional explicit path to SolidWorks template directory. |
| `AIMR_WEB_PORT` | Optional loopback port for the legacy local web workbench (`127.0.0.1` only, default `8621`). |

- **Local-First & Zero Telemetry**: The plugin runs 100% locally and makes zero remote telemetry or third-party AI API calls.
- **Strict Sandbox**: All MCP file boundaries reject `..` traversal, symlink escapes, Windows reserved names, and sensitive files (`.env`, `settings.bin`, `*.key`, `*.pem`, `*.pfx`, `*.p12`, `*.bin`).
- **Windows SolidWorks COM Note**: Native SolidWorks attachment (`GetActiveObject`) requires the MCP server and SolidWorks to run in the same interactive Windows desktop session and privilege level; headless/CI shells or Linux/macOS environments should use `--profile open`.

---

## Verification & CI / 工程验证与持续集成

GitHub Actions automatically runs cross-platform zero-COM CI on both **Ubuntu** and **Windows** ([.github/workflows/plugin-ci.yml](.github/workflows/plugin-ci.yml) & [.github/workflows/ci.yml](.github/workflows/ci.yml)):

```bash
# 1. Plugin packaging, cross-agent installer & PII/secret hygiene tests
python -B -X utf8 -m unittest tests.test_agent_plugin_packaging tests.test_solidworks_agent_mcp tests.test_workbench_mcp_v2 -v

# 2. Live stdio MCP protocol smoke test (zero COM)
python -B -X utf8 tools/mcp_smoke_client.py

# 3. Full zero-COM Python & Node workbench regression suite
python -B -X utf8 -m unittest discover -s tests -p "test_workbench_*.py"
node --test tests/test_workbench_*.cjs
```

---

## Documentation Index / 文档索引

- [Agent Plugin Quickstart & Cross-Agent Guide (plugin/README.md)](plugin/README.md)
- [SolidWorks Agent MCP Contract & Verification Guide (docs/SolidWorks Agent 插件.md)](docs/SolidWorks%20Agent%20插件.md)
- [Drawing Reconstruction Protocol (docs/工程图通用重建协议.md)](docs/工程图通用重建协议.md)
- [Legacy Desktop Workbench Guide (README_WORKBENCH.md)](README_WORKBENCH.md)
- [Changelog (CHANGELOG.md)](CHANGELOG.md) · [Contributing (CONTRIBUTING.md)](CONTRIBUTING.md) · [Security (SECURITY.md)](SECURITY.md)

---

## License

Licensed under **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** — compatible with OpenCASCADE / Gmsh and free for open-source distribution.
