# AIMR Mechanical CAD Agent Plugin (`aimr-cad`)

> **Turn any AI coding/chat agent (DeepSeek DSH, Antigravity, Codex, Claude Code, Cursor, Windsurf, Cherry Studio) into a rigorous mechanical CAD engineer — no separate AI API key or standalone CAD UI required.**
>
> **让任何常用 AI Agent（DeepSeek DSH / Antigravity / Codex / Claude Code / Cursor / Cherry Studio）直接具备「防瞎猜读图 + 可编辑 SolidWorks/OpenCASCADE 建模 + 独立 B-rep 验收 + 可编辑装配 + 国标出图/DFM/3D 有限元」能力，无需单独配中转 Key。**

---

## Why This Plugin Exists / 为什么做成 Agent 插件

General-purpose multimodal AI agents are great at conversing and writing code, yet fail reliably on real mechanical CAD tasks because they:
- Guess missing dimensions or miss dense details on multi-part drawings,
- Emit fragile one-shot SolidWorks COM scripts without process guards or reopen checks,
- Lock assembly components as `Fixed` and discard editable mates,
- Skip independent B-rep geometry metrology, GB/T standards, and DFM checks.

**`aimr-cad`** packages AIMR's battle-tested **Engineering Skills + Anti-Guess Rules + Unified Dual-Core MCP Server** into a single drop-in plugin:

| Layer | What Your AI Agent Gains |
| :--- | :--- |
| **Rules (`rules/AGENTS.md`)** | 7 non-negotiable mechanical engineering red lines (zero silent guessing, zoom-crop before claiming missing, independent B-rep + reopen audit, editable mates only, honest material/scope provenance). |
| **Skills (`skills/`)** | 3 distilled workflows + **13 verified mechanical playbooks (`S3–S15`)**: `cad-drawing-reconstruction` (v3 contract, R1–R12 pitfalls, cast lids, shells/ribs, swept elbows, 3D lofts, oblique valve bodies, helical springs/3D threads/turned shafts, 6-face cast enclosures, and spiral volute casings w/ subtractive `loft(mode="cut")`), `cad-editable-assembly` (multi-part assemblies, coupled geared sweeps & eccentric-slider Cardan-circle 360° dynamic clash sweeps), and `cad-gb-standards-and-verify` (multi-bend sheet metal, bent-leg cutouts, `2.5t+R` DFM, 1:1 4-layer laser-cut DXF, drafted injection-molded housings w/ uniform-wall shelling & 3D die-lock undercut audits, and C3D10 static/modal FEA + 3D SIMP topology optimization closed loop). |
| **Unified MCP Server (`--profile full`)** | **Zero-COM Cross-Platform Kernel** (34 tools + unified `--workspace-dir` sandbox: OpenCASCADE 3D CAD w/ 3D multi-bend hollow pipe sweeps, `op: "import_step"` hybrid blank / mold cavities, zero-font 3D vector text `op: "engrave_text"`, and 4-sided sheet-metal boxes `box_flanges` w/ corner reliefs & 1:1 cross flat DXF; **16 GB/ISO standard hardware & drivetrain COTS families** incl. helical gears, 90° bevel gears, GT2/3M/5M/8M timing pulleys & jaw/rigid couplings; external STEP automatic feature recognition & multi-body splitter `recognize_step_features`; **exact B-rep 3×3 inertia tensor & ROS URDF / MuJoCo MJCF exporter `analyze_mass_properties_and_urdf`**; **STEP AP242 semantic PMI / ISO 1101 GD&T annotation & CMM plan `annotate_step_pmi_gdt`**; zero-COM 3D shaded multi-view & hatched cutaway renderer + `.glb`/`.3mf` exporter `occ_render_step_preview`; single-file offline zero-CDN WebGL `.html` viewer `export_interactive_3d_html`; exact 3D B-rep STEP diff `occ_compare_steps`; ISO 286 fits / Monte-Carlo stack-ups / VDI 2230 bolted joints `analyze_tolerance_and_joint`; ISO 6336 gears / ISO 281 bearings / Goodman fatigue / helical springs `analyze_drivetrain_and_fatigue`; 3D ray-cast wall-thickness heatmap `analyze_wall_thickness`; B-rep CNC process planner & batch cost estimator `estimate_cnc_manufacturing`; cross-platform anti-guess drawing audit + independent STEP reopen ray/B-rep verification `occ_build_and_audit_reconstruction`; arbitrary-plane B-rep section slicer `occ_slice_section`; direct B-rep editing; 128-instance clash + `helical` / geared dynamic sweeps + exact 3D B-rep `min_clearance_mm`; 3D GCS mechanisms; 3D SIMP topology opt; vector DXF/PDF reading; GB/T 1800.2 A3 PDF+DXF drawings; 5-process DFM; single-part AND **multi-material conformal bonded assembly C3D10 static/modal/thermal FEA** `run_fea_c3d10` & `run_assembly_fea_c3d10` with **`render_interactive_html=true` 3D WebGL live stress & deformation viewer**) **+** **Guarded SolidWorks Native Suite** (9 tools: drawing zoom-crop, v3 draft scaffold, rational dimension closure + `section_scopes` / `junction_continuity` preflight, guarded single-PID async build, read-only reopen audit, transactional in-place part editing & fillet/chamfer finishing `solidworks_edit_part`, editable `.SLDASM` assembly). |

---

## One-Click Auto-Install / 一键自动下载接入

### Option A · Tell Your AI Agent (一句话让 AI 自己装)

> 请帮我自动安装 `https://github.com/sumengxx/aimr-cad` 机械 CAD 插件：根据当前系统运行官方一键安装脚本（Windows 运行 `install.ps1`，macOS/Linux 运行 `install.sh`），目标客户端选当前正在使用的 AI 客户端（`dsh` / `antigravity` / `codex` / `claude` / `cursor`），国内环境可附加清华 PyPI 镜像，使用 `--profile full`，并完成体检与 MCP 冒烟测试。

### Option B · One-Line Terminal Command / 一行终端命令自动装好

```powershell
# Windows PowerShell — DeepSeek Harness (DSH / dsh-desktop) + Tsinghua PyPI mirror
$env:AIMR_TARGET="dsh"; $env:AIMR_PIP_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# Windows PowerShell (Antigravity default; set $env:AIMR_TARGET="dsh"|"codex"|"claude"|"cursor" to switch)
irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# Upgrade existing installation (preserves workspace_dir)
$env:AIMR_UPGRADE="1"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
```

```bash
# macOS / Linux Bash — DeepSeek Harness (DSH) + optional PyPI mirror
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target dsh --pip-index-url https://pypi.tuna.tsinghua.edu.cn/simple

# macOS / Linux Bash (pass --target dsh|codex|claude|cursor --workspace-dir "$PWD" as needed)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash

# Upgrade existing installation (preserves workspace_dir)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --upgrade
```

---

## Manual Setup / 手动克隆接入

### 1. Install Dependencies / 安装依赖

```bash
git clone https://github.com/sumengxx/aimr-cad.git
cd aimr-cad
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\python.exe -m pip install -r requirements-plugin.txt

# macOS / Linux (Zero-COM OpenCASCADE + DFM + FEA + Drawings)
./.venv/bin/python -m pip install -r requirements-plugin.txt
```

### 2. Verify Your Environment / 一键环境体检

```bash
python tools/install_agent_plugin.py --check
```

### 3. Install Into Your AI Agent / 一键安装到对应客户端

Use `--profile full` (default: OpenCASCADE + SolidWorks), `--profile open` (pure cross-platform zero-COM), or `--profile solidworks` (SolidWorks-only minimal toolset). Optionally bind `--workspace-dir <your-cad-project>` so drawings and deliverables across all 43 tools stay inside your own project folder!

```bash
# DeepSeek Harness DSH (~/.dsh/skills/ + safely backs up & merges ~/.dsh/cordis.patch.yml)
python tools/install_agent_plugin.py --target dsh --profile full --write-dsh-config

# Antigravity (~/.gemini/config/plugins/aimr-cad/)
python tools/install_agent_plugin.py --target antigravity --profile full

# Codex (~/.codex/skills/ + safely backs up & auto-merges ~/.codex/config.toml)
python tools/install_agent_plugin.py --target codex --profile full --write-codex-config

# Claude Code (prints plugin/MCP config or installs project .mcp.json)
python tools/install_agent_plugin.py --target claude --profile full --workspace-dir /path/to/your-project

# Cursor (writes/prints .cursor/mcp.json + .cursor/rules/aimr-cad.mdc)
python tools/install_agent_plugin.py --target cursor --profile full --workspace-dir /path/to/your-project

# Preview changes safely without writing anything
python tools/install_agent_plugin.py --target antigravity --dry-run
```

---

## Recommended First Prompts / 推荐首条提示词

- **From an Engineering Drawing (Image / PDF / DXF)**:
  > "Crop and inspect every BOM region on `./drawings/bracket.png`, list explicit vs derived vs missing dimensions, and rebuild an editable SolidWorks part with independent B-rep verification."
- **Editable Multi-Part Assembly**:
  > "Assemble the verified parts in `./parts/` into an editable SolidWorks `.SLDASM` keeping coaxial and coincident mates (base fixed only), verify zero interference and reopen mate health."
- **Cross-Platform Pure Open-Source CAD + Drawing + FEA**:
  > "Build a 120×70×12 mm Q235B mounting plate with 4×Ø9 mounting holes (96×48 spacing) and a Ø36 center bore, run CNC DFM audit, export GB A3 PDF + 8-layer DXF, and verify deflection under 2 kN with C3D10 FEA."

---

## Security & Workspace Safety / 安全与路径边界

- **100% Local-First & Zero Telemetry**: No remote API keys or cloud uploads are performed by the plugin itself — your host AI Agent provides the intelligence while the plugin executes locally.
- **Strict Sandbox**: Path traversal (`..`) and sensitive files (`.env`, `settings.bin`, `*.key`, `*.pem`, `*.pfx`, `*.p12`, `*.bin`) are blocked across all MCP tools.
- **External Workspace Isolation**: When `--workspace-dir` (or `AIMR_USER_WORKSPACE`) is set, all crops, preflight drafts, run logs, and delivered models stay strictly inside your project folder without modifying the plugin repository.
- **SolidWorks COM Session Note (Windows)**: Attaching to a live SolidWorks instance (`GetActiveObject`) requires the MCP server and SolidWorks to run in the same interactive Windows desktop session and UAC privilege level; in headless/CI shells or on Linux/macOS, use `--profile open`.

---

## License

Licensed under **GNU GPL v3.0** (`../LICENSE`).
