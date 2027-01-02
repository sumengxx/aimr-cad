<div align="center">

<img src="assets/aimr_icon_256.png" alt="aimr-cad logo" width="112" height="112">

# aimr-cad

### The Mechanical CAD & CAE MCP Plugin for AI Agents

*Turn **DeepSeek DSH**, Antigravity, Claude Code, Codex, Cursor, Windsurf, or Cherry Studio into a rigorous mechanical CAD engineer — anti-guess drawing audit, editable OpenCASCADE & SolidWorks modeling, 360° dynamic clash checking, 3D shaded cutaways (PNG / GLB / 3MF), GB/T A3 drawings (PDF + DXF), 5-process DFM, and 3D C3D10 FEA. Zero extra AI API keys.*

<p>
  <a href="https://sumengxx.github.io/aimr-cad/"><img src="https://img.shields.io/badge/Live%203D%20Demo-Try%20in%20Browser-10b981?style=flat-square&logo=webgl&logoColor=white" alt="Live 3D Interactive Demo"></a>
  <a href="https://github.com/sumengxx/aimr-cad/actions/workflows/plugin-ci.yml"><img src="https://github.com/sumengxx/aimr-cad/actions/workflows/plugin-ci.yml/badge.svg" alt="Plugin CI"></a>
  <a href="https://github.com/sumengxx/aimr-cad/releases/latest"><img src="https://img.shields.io/badge/Release-v1.9.0-0f6a52.svg" alt="Release v1.9.0"></a>
  <a href="#-mcp-profiles--tool-reference"><img src="https://img.shields.io/badge/MCP-43%20Tools%20%C2%B7%2010%20Resources-2563eb.svg" alt="MCP 43 Tools"></a>
  <a href="requirements-plugin.txt"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB.svg" alt="Python 3.11+"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPLv3-blue.svg" alt="License: GPL v3"></a>
</p>

<p>
  <b><a href="https://sumengxx.github.io/aimr-cad/">🚀 Live 3D Interactive Demo (Zero Install)</a></b> ·
  <b>English</b> ·
  <a href="README_CN.md">简体中文</a> ·
  <a href="#-verified-showcase">Showcase</a> ·
  <a href="#-quick-start">Quick Start</a> ·
  <a href="#-try-it-in-10-seconds">10s Demos</a> ·
  <a href="#-how-it-works">Architecture</a>
</p>

</div>

---

## ✨ Verified Showcase

> **👉 [Open the Live 3D Interactive Demo in Your Browser (`sumengxx.github.io/aimr-cad`)](https://sumengxx.github.io/aimr-cad/)** — spin, slice (X/Y/Z cutaway), explode, animate 52-part linear stages / 33-part gear pumps / 40-part presses, and inspect live **3D WebGL C3D10 FEA Von Mises stress & harmonic deformation pulsing** with **zero install**!

*Every image below was generated directly from verified `.STEP` B-rep solids by `aimr-cad`'s built-in cross-platform zero-COM renderer (`occ_render_step_preview`), CAE engines (`run_assembly_fea_c3d10`, `analyze_wall_thickness`), and drawing engine (`render_gb_drawing`) — **zero SolidWorks COM required**.*

| 49-Instance Industrial Spur Gear Reducer (`Y=0` 3D Cutaway) | Auto-Generated GB/T 14689 A3 Assembly Drawing (PDF + 8-Layer DXF) |
| :---: | :---: |
| ![49-Part Industrial Spur Gear Reducer 3D Cutaway](assets/showcase/industrial_gearbox_49inst_y0_cutaway.png) | ![49-Part Industrial Spur Gear Reducer A3 Assembly Drawing](assets/showcase/industrial_gearbox_49inst_a3_drawing.png) |
| **`255 × 208 × 170.15 mm` · 49 solid bodies · `100,829` STEP entities · `0` clashes across 360° coupled 2:1 gear mesh** | **Auto-grouped 15-row GB/T 10609.2 BOM (`49` pcs · `14.876 kg`) · `15/15` exploded ISO balloons** |

### Flagship Industrial Mechanical Systems Trilogy *(54 Unique Parts · 125 Instances · Zero COM · 0 Clashes)*

| #1 `AIMR-CSP15` 15 kN Crank-Slider Press (40 pcs · `X=0` Cutaway) | #2 `AIMR-HGP16` 16 MPa Gear Pump (33 pcs · `Z=12.1` Mesh Cutaway) |
| :---: | :---: |
| ![AIMR-CSP15 40-Instance Crank-Slider Press 3D Cutaway](assets/showcase/trilogy_csp15_press_40inst_cutaway.png) | ![AIMR-HGP16 33-Instance Hydraulic Gear Pump 3D Cutaway](assets/showcase/trilogy_hgp16_pump_33inst_cutaway.png) |
| **40 bodies (`46.27 kg`) · `import_step` die cavity · 3D bent lube pipe · 360° stroke `0` clashes** | **33 bodies (`8.23 kg`) · 1:1 counter-rotating involute mesh (`11/11` clear) · 3D relief valve & dual pipes** |

| #3 `AIMR-LMS200` Dual-Rail 1610 Linear Stage (52 pcs · `Y=0` Cutaway) | Pure Open-Source C3D10 Thermo-Hydraulic Visual FEA (`16 MPa + ΔT=+60°C`) |
| :---: | :---: |
| ![AIMR-LMS200 52-Instance Precision Linear Stage 3D Cutaway](assets/showcase/trilogy_lms200_stage_52inst_cutaway.png) | ![AIMR-HGP16 C3D10 Thermo-Hydraulic Visual FEA](assets/showcase/trilogy_hgp16_c3d10_thermohydraulic_fea.png) |
| **52 bodies (`7.00 kg`) · 12-turn ground helical groove · `140 mm` / 14-rev coupled sweep `0` clashes** | **`fixed_bores` tie-bolts + cavity pressure + thermal coupling · `HT250→45_QT` (`SF=1.12`) · `0` neg Jacobians** |

### New in `v1.9.0` *(16 Drivetrain COTS Families · STEP AP242 Semantic PMI/GD&T · B-Rep Inertia/URDF · Interactive 3D WebGL FEA)*

| 16 Drivetrain COTS Families (Helical · 90° Bevel · HTD-5M Pulley · Jaw Coupling) | STEP AP242 Semantic PMI & ISO 1101 / GB/T 1182 GD&T Sheet |
| :---: | :---: |
| ![16 Drivetrain COTS Families Quartet](assets/showcase/v190_drivetrain_cots_quartet_3d.png) | ![STEP AP242 Semantic PMI and GDT Sheet](assets/showcase/v190_step_ap242_pmi_gdt_sheet.png) |
| **Watertight single B-rep solids (`bodies=1`, `0` warnings) · smooth C1 twisted helical loft, tapered bevel cone, dual-flange HTD pulley & jaw/rigid couplings** | **Auto-bound to real B-rep datums/bores · strict ISO 1101 validation, MMC bonus tolerance, AP242 `.step` & CMM plan** |

### Highlights from `v1.8.0` *(Multi-Material Assembly FEA · 3D Wall-Thickness Heatmap · 3D Engraved Text · 4-Sided Sheet-Metal Box)*

| Multi-Material Assembly C3D10 Thermal FEA (`40Cr` + `6061`, `ΔT=+100°C`) | 3D Ray-Cast Wall-Thickness Heatmap (`1.0 mm` Thin Floor Alert) |
| :---: | :---: |
| ![Multi-Material Assembly C3D10 Thermal FEA](assets/showcase/v180_multimaterial_assembly_fea_thermal.png) | ![3D Ray-Cast Wall Thickness Heatmap](assets/showcase/v180_wall_thickness_heatmap_3d.png) |
| **Conformal `occ.fragment` C0 bond · `0.75 s` · `2.5e-15` residual · detects `6061` weakest link** | **Per-face OCC outward normals · pinpoints `1.00 mm` floor (`22.4% < 1.5 mm`) in crimson** |

| Zero-Font 3D Engraved & Embossed Text (`op: "engrave_text"`) | 4-Sided Sheet-Metal Enclosure Box (`box_flanges` + 1:1 Cross DXF) |
| :---: | :---: |
| ![Zero-Font 3D Engraved and Embossed Nameplate](assets/showcase/v180_engrave_text_nameplate_3d.png) | ![4-Sided Sheet-Metal Box with Corner Reliefs](assets/showcase/v180_sheet_metal_4sided_box_3d.png) |
| **Watertight single B-rep solid (`bodies=1`) · recessed `AIMR-V1.8` + raised `DN25 PN16`** | **`100×80×25 mm` · cylindrical 90° bends · `0.5 mm` corner seams + 4 corner relief cutouts** |

<details>
<summary><b>More Verified 3D Cutaways (24-Part Feed Check Valve · 14-Rib Pump Housing · Oblique Cast Valve Body)</b></summary>

<br>

| 11-Part / 24-Instance Feed Check Valve (`Y=0` Cutaway) | 6-View Centrifugal Pump Suction Housing (14 Radial Ribs + `8°` Discharge) |
| :---: | :---: |
| ![Feed Check Valve 24-Instance 3D Cutaway](assets/showcase/feed_check_valve_24inst_preview_3d.png) | ![Centrifugal Pump Suction Housing 3D Cutaway](assets/showcase/suction_end_housing_preview_3d.png) |
| **`264 × 206 × 383 mm` · 24 bodies · `0` clashes · alternating GB/T 4457.5 hatching** | **`333.3 × 335.3 × 100.5 mm` · `0.0014%` SW/OCC volume parity · `16/16` checks passed** |

![Oblique Cast Aluminium Valve Body 3D Cutaway](assets/showcase/valve_body_cast_preview_3d.png)
*Oblique Cast Aluminium Valve Body (`208 × 94.64 × 148 mm`, `Z=0` Flow-Passage Cutaway)*

</details>

---

## 🎯 Why `aimr-cad`?

General-purpose AI agents can write CAD scripts, yet routinely break on real mechanical engineering work: they guess missing drawing dimensions, declare success when an API returns no error despite missing cuts, lock assemblies as `Fixed`, or crash SolidWorks COM sessions.

`aimr-cad` solves this with an **anti-guess engineering protocol + dual CAD/CAE MCP server** that plugs straight into the AI agent you already use:

| Without `aimr-cad` | With `aimr-cad` |
| :--- | :--- |
| Guesses hidden dimensions or misses dense drawing callouts | Mandatory zoom-crop (`cad_crop_drawing_region`) + rational linear dimension closure (`AMBIGUOUS_DIMENSIONS` hard gate before CAD) |
| Blindly trusts "no API error" as geometry proof | Independent B-rep metrology (bounds, cylinders, 3D ray material intervals, volume, threads) + read-only reopen SHA-256 verification |
| Locks assembly components as `Fixed` and ignores clashes | Editable mates only (base fixed) + exact 3D Boolean static & 360° coupled dynamic clash sweeping (`up to 128 instances`) |
| Windows-only brittle COM scripts, no CAE or drawings | **34 cross-platform zero-COM tools** (OpenCASCADE CAD + `engrave_text` + 4-sided sheet-metal boxes + `import_step` + 3D hollow pipes, **16 GB/ISO COTS drivetrain families**, **STEP AFR & multi-body splitter**, **STEP AP242 semantic PMI/GD&T**, **exact B-rep 3×3 inertia tensor & ROS URDF/MuJoCo exporter**, **3D wall-thickness heatmap**, **ISO 6336/ISO 281/Goodman/spring calculators**, 3D cutaways/GLB/3MF, offline WebGL HTML viewer & **interactive 3D WebGL FEA stress/pulse viewer**, 3D STEP diff, ISO 286/VDI 2230, B-rep CNC costing, 5-process DFM, A3 PDF/DXF drawings, **single-part & multi-material assembly C3D10 FEA**, 3D SIMP) **+ 9 guarded SolidWorks native tools** (incl. in-place `solidworks_edit_part`) |

---

## ⚡ Quick Start

Works natively with **DeepSeek Harness (`DSH` / `dsh-desktop`)** · **Antigravity** · **Claude Code** · **Codex** · **Cursor** · **Windsurf** · **Cherry Studio** — **100% local, zero extra AI API keys**.

### Option 1 · One-Line Terminal Install *(Recommended)*

**Windows (PowerShell 5.1 / 7+):**
```powershell
# Install for Antigravity (default)
irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# Install for DeepSeek Harness (DSH / dsh-desktop — auto-merges cordis.patch.yml + skills)
$env:AIMR_TARGET="dsh"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# Switch target client: dsh | codex | claude | cursor (optional custom PyPI mirror via $env:AIMR_PIP_INDEX_URL)
$env:AIMR_TARGET="claude"; $env:AIMR_WORKSPACE_DIR="$PWD"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex

# Upgrade existing install (preserves workspace_dir)
$env:AIMR_UPGRADE="1"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
```

**macOS / Linux (Bash):**
```bash
# Install for Antigravity (default)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash

# Install for DeepSeek Harness (DSH — auto-merges cordis.patch.yml + skills)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target dsh

# Switch target client: dsh | codex | claude | cursor (add --pip-index-url <mirror> if needed)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --target claude --workspace-dir "$PWD"

# Upgrade existing install (preserves workspace_dir)
curl -fsSL https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.sh | bash -s -- --upgrade
```

> **DeepSeek Harness (`DSH`) Note**: `--target dsh` copies all 3 CAD skills to `~/.dsh/skills/`, installs the 7 engineering red lines to `~/.dsh/AIMR_CAD_RULES.md`, and idempotently merges `@deepseek-ai/dsh-mcp-client` (`transport: stdio`) into `~/.dsh/cordis.patch.yml` (plus existing `desktop`/`web` profiles) with automatic `.bak` backups. Restart `dsh` / `dsh-desktop` or run `dsh --dump-config` to verify.

### Option 2 · Zero-Typing Install *(Paste to Your AI Agent)*

> Please install the `https://github.com/sumengxx/aimr-cad` mechanical CAD plugin using its official one-line installer (`install.ps1` on Windows PowerShell or `install.sh` on macOS/Linux) targeting my current AI client (`dsh`, `antigravity`, `codex`, `claude`, or `cursor`) with `--profile full`, and verify it passes the environment doctor and live MCP smoke test.

<details>
<summary><b>Option 3 · Manual Git Clone, Custom Client Registration & Cherry Studio / Generic MCP</b></summary>

```bash
git clone https://github.com/sumengxx/aimr-cad.git
cd aimr-cad
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\python.exe -m pip install -r requirements-plugin.txt
# macOS / Linux
./.venv/bin/python -m pip install -r requirements-plugin.txt

# 1. Environment doctor
python -B -X utf8 tools/install_agent_plugin.py --check

# 2. Register into your AI client
python -B -X utf8 tools/install_agent_plugin.py --target dsh --profile full --write-dsh-config
python -B -X utf8 tools/install_agent_plugin.py --target antigravity --profile full
python -B -X utf8 tools/install_agent_plugin.py --target codex --profile full --write-codex-config
python -B -X utf8 tools/install_agent_plugin.py --target claude --profile full --workspace-dir /path/to/your-project
python -B -X utf8 tools/install_agent_plugin.py --target cursor --profile full --workspace-dir /path/to/your-project

# 3. Cherry Studio / Cline / any stdio MCP client: print ready-to-paste JSON, TOML & DSH YAML
python -B -X utf8 tools/install_agent_plugin.py --target print --profile full
```

</details>

---

## 🚀 Try It in 10 Seconds

Copy any prompt below into your AI agent right after installing:

1. **10-Second 3D-Printable Involute Gear *(Works on Windows / macOS / Linux — Zero SolidWorks)***
   > Use `aimr-cad` to generate a GB/T 1357 module-2, 20-tooth, 16 mm face-width involute spur gear with a Ø14 keyed bore as `.STEP`, then run `occ_render_step_preview` to output a `Y=0` 3D cutaway PNG, interactive `.glb`, and 3D-printable `.3mf`.

2. **Full Cross-Platform Engineering Loop *(CAD + DFM + A3 Drawing + Hydraulic C3D10 FEA)***
   > Use `aimr-cad` to model a 45-steel pressurized sleeve (OD Ø50, ID Ø30, height 50 mm), verify it with B-rep metrology, run a CNC DFM audit, export a GB/T 14689 A3 drawing (PDF + 8-layer DXF), and run 3D C3D10 FEA with 10 MPa internal hydraulic pressure.

3. **Guarded Native SolidWorks Drawing Reconstruction or In-Place Fillet Finishing *(Windows + SolidWorks)***
   > Zoom-crop `./drawing.png`, audit every dimension chain with zero silent guessing, rebuild an editable native SolidWorks `.SLDPRT`, and pass independent B-rep + read-only reopen SHA verification — or inspect an existing `.SLDPRT` with `solidworks_edit_part` and safely add R3 fillets.

---

## 🏭 Real-World Benchmark

End-to-end stress test executed 100% through `aimr-cad v1.6.1` zero-COM MCP tools on a **Single-Stage Industrial Spur Gear Reducer** (`i = 2:1`, `m = 3.0 mm`, `z1 = 18 / z2 = 36`, `a = 81.20 mm` with GB/T 10095 backlash):

| Verification Stage | MCP Tool Used | Measured Result |
| :--- | :--- | :--- |
| **15 Unique Parts (7 Custom + 8 COTS)** | `occ_build_part` + `generate_cots_standard_part` + `occ_measure_and_accept_step` | `15/15` single-body B-rep verified, `0` warnings (involute gears: `20,076` & `39,732` STEP entities) |
| **49-Instance 3D Boolean Clash Audit** | `occ_assemble_and_check_clash` | Caught a real **`2.50 mm`** hex-bolt wrench collision against the `Y=±36` cast wall on pass 1 → fixed with bolt ears → **`0` static clashes**, `0.05 mm` split-plane clearance, `6/6` M8 thread engagements auto-classified |
| **360° Coupled 2:1 Gear-Mesh Sweep** | `occ_assemble_and_check_clash` (`coupled_drives`, `ratio=-0.5`) | **`11/11` stations `CLEARANCE_OK`** across 5 sub-tooth involute contact phases (`100,829` STEP entities, `14.875 kg`) |
| **3D C3D10 Static + Modal FEA** | `run_fea_c3d10` (`40Cr` shaft & `HT250` housing) | **Output shaft**: `SF = 4.97` (`158.1 MPa` P99.5 VM, `f1 = 758.9 Hz`, equilibrium err `8.77e-13`, `0.45 s`) · **Lower housing (`4.0 MPa` `radial_bore`)**: analytical resultant `-9,817.6 N` matched to 5 digits, `SF = 15.57`, equilibrium err `3.75e-14` (`1.70 s`) |
| **GB/T 14689 A3 Drawings + Factory ZIP** | `render_gb_drawing` + `dfm_audit_part` + `build_factory_release_pack` | Grouped 15-row BOM (`49` pcs) + `15/15` balloons + 8-layer DXF + honest DFM gating + `18/18` SHA-256 verified ZIP |

---

## 🧠 How It Works

```mermaid
flowchart LR
    A["Drawing / Prompt\n(PNG · PDF · DXF · Text)"] --> B["Anti-Guess Audit\nZoom-Crop + Rational Closure"]
    B --> C{"Dual CAD Kernel"}
    C -->|"Cross-Platform Zero-COM"| D["OpenCASCADE / Gmsh\n(STEP · B-Rep · COTS · 128-Part Asm)"]
    C -->|"Windows + SolidWorks"| E["Guarded Native SW\n(Single-PID · Reopen SHA · In-Place Edit)"]
    D --> F["Independent Verification\nB-Rep Metrology · Ray Intervals · 360° Clash"]
    E --> F
    F --> G["Factory Deliverables\n3D Cutaway PNG/GLB/3MF · A3 PDF/DXF · DFM · C3D10 FEA · SHA-256 ZIP"]
```

### Experience Layer (`plugin/`)
- **7 Always-On Engineering Red Lines** ([plugin/rules/AGENTS.md](plugin/rules/AGENTS.md)): zero silent guessing, zoom-crop before claiming missing, independent verification, editable mates only, honest material/tolerance provenance, guarded native CAD hygiene.
- **3 Progressive-Disclosure Skills + 13 Verified Playbooks (`S3–S15`)**:
  - [`cad-drawing-reconstruction`](plugin/skills/cad-drawing-reconstruction/SKILL.md) — v3 contract, R1–R12 pitfalls, cast lids, shells & ribs, swept elbows, 3D lofts, oblique valve bodies, helical springs/3D threads/shafts, 6-face cast enclosures, and spiral volute casings.
  - [`cad-editable-assembly`](plugin/skills/cad-editable-assembly/SKILL.md) — single-sheet multi-part assemblies, coupled geared sweeps, and eccentric-slider ternary pumps.
  - [`cad-gb-standards-and-verify`](plugin/skills/cad-gb-standards-and-verify/SKILL.md) — multi-bend sheet metal & laser-cut DXF, drafted injection-molded housings & 3D die-lock undercut audits, and C3D10 FEA + 3D SIMP topology light-weighting.

### MCP Profiles & Tool Reference

| Profile | Server Name | Scope | Platforms |
| :--- | :--- | :--- | :--- |
| `--profile full` *(Recommended)* | `aimr-cad-plugin` `1.9.0` | **43 tools · 10 resources · 5 prompts** (all OpenCASCADE/CAE + guarded SolidWorks tools) | Windows / macOS / Linux *(native SW steps on Windows)* |
| `--profile open` *(Default)* | `ai-modeling-robot` `2.0.0` | **34 zero-COM tools · 5 resources · 3 prompts** (pure open-source CAD/CAE/drawings) | Windows / macOS / Linux |
| `--profile solidworks` | `aimr-solidworks-agent` | **9 tools · 5 resources · 2 prompts** (drawing crop, guarded SW build, in-place edit, editable assembly) | Windows + SolidWorks 2020–2025 |

<details>
<summary><b>View All 43 MCP Tools (Click to Expand)</b></summary>

#### Cross-Platform Zero-COM Kernel (34 Tools)
- **Parametric CAD, Text Engraving, Sheet-Metal Box, 16 Drivetrain COTS & STEP AFR**: `occ_validate_and_autofix`, `occ_build_part` (extrude, revolve, `loft`, 3D multi-bend hollow `sweep` & `cut_sweep`, shell, draft, helix, asymmetric chamfer, **`engrave_text`** zero-font 3D engraved/embossed lettering, **`sheet_metal_base`** bends & 4-sided **`box_flanges`** with corner reliefs + 1:1 cross flat DXF, **`import_step`** hybrid blank machining & instant mold cavities), `recognize_step_features` (external STEP AFR: counterbores, countersinks, PCD bolt-hole circles, stepped-shaft tables, multi-body contact matrix & standalone `.STEP` splitter), `occ_inspect_step_topology`, `occ_direct_edit_step`, `import_external_step`, `generate_cots_standard_part` (**16 GB/ISO standard families**: fasteners, bearings, spur gears + new **helical gears `helical_gear`**, **90° bevel gears `bevel_gear`**, **GT2/3M/5M/8M timing pulleys `timing_pulley`**, and **jaw/rigid flanged couplings `shaft_coupling`**)
- **Metrology, Inertia/URDF, STEP AP242 PMI, Wall Thickness, 3D Diff & Interactive HTML**: `occ_measure_and_accept_step`, **`analyze_mass_properties_and_urdf`** (exact OpenCASCADE volume, CoM, surface area, 3×3 inertia tensor, principal moments/axes/quaternion, multi-material Steiner aggregation & ready-to-paste **ROS URDF / MuJoCo MJCF** XML), **`annotate_step_pmi_gdt`** (STEP AP242 semantic PMI embedding, ISO 1101 / GB/T 1182 datum validation & MMC bonus tolerance, CMM inspection JSON & 3D PMI callout sheet PNG), `analyze_wall_thickness` (3D ray-cast surface wall thickness distribution, top-5 thin hotspots & 2×2 traffic-light heatmap PNG), `occ_compare_steps` ("Git Diff for 3D CAD": exact Boolean added/removed volume, IoU, bidirectional Hausdorff & 4-view diff PNG), `occ_slice_section`, `occ_render_step_preview` (pixel-exact Z-buffer + GB/T 4457.5 hatched 3D cutaway PNG + `.glb` + `.3mf`), `export_interactive_3d_html` (single-file zero-CDN WebGL viewer with X/Y/Z clip plane, explode & 6-DOF animation), `occ_build_and_audit_reconstruction`
- **Assemblies & Mechanisms**: `occ_assemble_and_check_clash` (up to 128 instances, mates, thread classification, `helical` & coupled geared 360° dynamic clash sweeps, exact `min_clearance_mm`), `solve_mechanism_gcs`, `build_mechanism_simulation`
- **Drawings, DFM, CNC Costing, Drivetrain/Fatigue/Fits, Interactive 3D WebGL FEA & Packaging**: `vector_read_drawing`, `render_gb_drawing` (GB/T 14689 A3 PDF + 8-layer AutoCAD DXF, grouped BOM & up to 28 balloons), `dfm_audit_part` (5 industrial processes + aliases), `estimate_cnc_manufacturing` (B-rep turning/3-axis/5-axis classification, non-billet advisories, billet & BTF, cycle time, 1/10/100/1000 planning quotes & DFC levers), `analyze_tolerance_and_joint` (ISO 286 fits, Worst-Case/RSS/100k Monte-Carlo stack-ups & VDI 2230 bolted joints), `analyze_drivetrain_and_fatigue` (ISO 6336 spur/helical gear strength, ISO 281 `L10h` bearing life, Marin/Neuber/Goodman/Basquin fatigue & helical compression springs), `run_fea_c3d10` & `run_assembly_fea_c3d10` (single-part & 2–12 part multi-material conformal bonded assembly C3D10 static/modal/thermal/torque/pressure/`fixed_bores` FEA + 2-level convergence + stress PNG + new **`render_interactive_html=true` zero-CDN interactive 3D WebGL stress & live deformation viewer**), `list_topology_presets`, `run_topology_optimization_3d` (3D SIMP), `build_factory_release_pack`
- **Legacy / GB Knowledge Base**: `check_instruction`, `build_part`, `edit_model`, `ask_gb`

#### Guarded SolidWorks Native Suite (9 Tools)
- `cad_crop_drawing_region`, `solidworks_init_reconstruction_draft`, `solidworks_preflight_reconstruction`, `solidworks_get_native_host`, `solidworks_build_reconstruction` (`async_mode`), `solidworks_read_reconstruction_result`, `solidworks_edit_part` (`preflight` / `inspect` / `apply` / `status` + `async_mode` in-place cut/dim/fillet/chamfer), `solidworks_assemble_editable`, `solidworks_reconstruction_guide`

</details>

---

## 🔒 Security, Privacy & CI

- **100% Local-First & Zero Telemetry**: Runs purely on your machine; never sends CAD files or telemetry to external servers.
- **Strict Workspace Sandbox**: Rejects `..` traversal, symlink escapes, Windows reserved names, and sensitive files (`.env`, `settings.bin`, `*.key`, `*.pem`, `*.pfx`, `*.p12`, `*.bin`).
- **Guarded Native SolidWorks COM**: Single-PID live host check, isolated worker processes (`--_assembly-worker`, `--_edit-worker`), `preflight_sha256` binding, and mandatory read-only reopen verification.
- **Cross-Platform CI**: Every release is verified on both **Ubuntu** and **Windows** via GitHub Actions ([plugin-ci.yml](.github/workflows/plugin-ci.yml) & [ci.yml](.github/workflows/ci.yml)).

<details>
<summary><b>Environment Variables & Optional Standalone Desktop Workbench (v4.8.0)</b></summary>

| Environment Variable | Purpose |
| :--- | :--- |
| `AIMR_USER_WORKSPACE` | Authorized project directory for drawing reads, crops, drafts, and CAD deliverables. |
| `AIMR_OFFLINE=1` | Enforces strict offline operation (disables update checks). |
| `AIMR_SW_TLB` | Optional explicit path to SolidWorks `sldworks.tlb` (auto-discovers SW 2020–2025). |
| `AIMR_SW_TEMPLATE_DIR` | Optional explicit path to SolidWorks template directory. |
| `AIMR_WEB_PORT` | Optional loopback port for the standalone local workbench (`127.0.0.1`, default `8621`). |

**Optional Standalone Desktop Workbench (`v4.8.0`)**: AIMR also ships a local zero-CDN WebGL desktop workbench with real-time sectioning, face/edge direct editing, 3D clash highlighting, 6-DOF mechanism animation, 3D SIMP topology optimization, and local **Ollama** / **LM Studio** discovery. See **[README_WORKBENCH.md](README_WORKBENCH.md)**.

```powershell
py -3.13 -m pip install -r requirements-workbench.txt
py -3.13 tools/desktop_shell.py   # or: py -3.13 run_web.py
```

</details>

---

## 🗺️ Roadmap

- [x] Dual-core MCP server (`43` tools · `10` resources · `5` prompts) across DeepSeek DSH, Antigravity, Claude Code, Codex, Cursor, Windsurf & Cherry Studio
- [x] Zero-COM 3D shaded cutaway renderer (`PNG` + `.glb` + `.3mf`), standalone offline WebGL `.html` viewer & cross-platform anti-guess reconstruction audit
- [x] Guarded in-place SolidWorks editing & fillet/chamfer finishing (`solidworks_edit_part`)
- [x] 128-instance 3D assemblies with 360° coupled gear-mesh sweeps & grouped GB/T A3 BOM drawings
- [x] Single-part & **multi-material conformal bonded assembly C3D10 FEA** (with **`render_interactive_html=true` zero-CDN 3D WebGL stress & animated deformation viewer**), 3D wall-thickness heatmap (`analyze_wall_thickness`), ISO 6336/ISO 281/Goodman/spring calculators (`analyze_drivetrain_and_fatigue`), STEP AFR & multi-body splitter (`recognize_step_features`), zero-font 3D text (`engrave_text`) & 4-sided sheet-metal boxes (`box_flanges`)
- [x] Expanded **16-family COTS drivetrain catalog** (`helical_gear`, `bevel_gear`, `timing_pulley` GT2/3M/5M/8M, `shaft_coupling` elastomeric jaw & rigid flanged)
- [x] **STEP AP242 semantic PMI / ISO 1101 GD&T annotation export** (`annotate_step_pmi_gdt`: AP242 `.step` + CMM plan + 3D PMI sheet) & **exact B-rep 3×3 inertia tensor / ROS URDF & MuJoCo MJCF exporter** (`analyze_mass_properties_and_urdf`)

---

## 📚 Documentation & Community

- [简体中文完整首页 (README_CN.md)](README_CN.md) · [Plugin Quickstart (plugin/README.md)](plugin/README.md)
- [SolidWorks Agent Contract (docs/SolidWorks Agent 插件.md)](docs/SolidWorks%20Agent%20插件.md) · [Drawing Protocol (docs/工程图通用重建协议.md)](docs/工程图通用重建协议.md)
- [Changelog (CHANGELOG.md)](CHANGELOG.md) · [Contributing (CONTRIBUTING.md)](CONTRIBUTING.md) · [Security (SECURITY.md)](SECURITY.md)

## 📄 License

Licensed under **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** — compatible with OpenCASCADE / Gmsh and free for open-source distribution.

---

<p align="center">
  If <b>aimr-cad</b> saves you hours of CAD debugging or sparks a new AI-engineering workflow, consider giving it a ⭐ on GitHub!
</p>
