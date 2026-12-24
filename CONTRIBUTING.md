# Contributing to AI Modeling Robot Workbench (AIMR) · 贡献指南

感谢你关注并参与 **AI Modeling Robot Workbench (AIMR)** 开源项目！无论提交 Bug 反馈、国标/ISO 工艺规则、新标准件族、前端交互优化还是多版本 SolidWorks 适配，我们都非常欢迎。

Thank you for contributing to **AIMR**! Bug reports, engineering standard tables, CAD primitives, UI improvements, and SolidWorks compatibility fixes are all welcome.

---

## 1. 开发环境搭建 / Development Setup

- **OS**: Windows 10/11 (x64) for full SolidWorks COM + desktop shell; Linux/macOS supported for pure OpenCASCADE 3D CAD, DFM, GB A3 PDF, and backend development.
- **Python**: 3.11 – 3.13
- **Node.js**: 18+ (for zero-dependency `node:test` UI unit tests and syntax checks)

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-workbench.txt
.\.venv\Scripts\python.exe tools\workbench_doctor.py
```

---

## 2. 提交前必跑质量门禁 / Mandatory Pre-PR Verification Gates

所有 PR 必须保证 **零 SolidWorks COM 依赖即可在 CI 全绿通过**（`sw_solver_calls = 0`）：

```powershell
# 1. Python 零 COM 全量回归测试（含 MCP v2 与矢量读图）
py -3.13 -m unittest discover -s tests -p "test_workbench_*.py"
py -3.13 tools/mcp_smoke_client.py

# 2. 前端 JS/CJS 语法检查 + Node UI 单元测试
Get-ChildItem web/workbench/*.js, tests/test_workbench_*.cjs | ForEach-Object { node --check $_.FullName }
node --test tests/test_workbench_*.cjs

# 3. 环境自检与发布安全门禁（校验无密钥、无隐私路径、干净目录可启动）
py -3.13 tools/workbench_doctor.py
py -3.13 tools/package_release.py --verify-boot
```

---

## 3. 模块职责导览 / Codebase Architecture

核心代码按职责解耦，原入口模块均保持向后兼容门面（Facade）：

| 目录 / 模块 | 职责说明 |
| --- | --- |
| `src/core/occ_builder.py` / `occ_assembly.py` / `step_importer.py` | 纯开源 OpenCASCADE 3D 建模（20+ 特征含 `cut_sweep`/`cosmetic_thread`）、多件装配与 3D 干涉红区网格、外部 `.STEP` 导入 |
| `src/core/occ_step_measurement.py` → `occ_req_parser.py` → `occ_completeness_audit.py` → `occ_acceptance.py` | 独立 STEP B-rep 测量、自然语言/蓝图需求解析、特征树完整性审计与建后验收门禁 |
| `src/core/language_design_facts.py` → `language_design_search.py` → `language_design_delivery.py` → `workbench_language_design.py` | L1 语言驱动设计需求抽取与追问、多轮瓶颈寻优与无解诊断、来源台账与报告、会话持久化主控 |
| `src/core/model_adapters.py` / `nl_constraint_parser.py` / `factory_release_pack.py` | 多模型路由与 Ollama/LM Studio 自动发现、工程约束 IR 原文溯源、6 目录工厂发布包 |
| `src/drawing/gb_tolerance_standards.py` → `part_dim_extractor.py` → `gdt_engine.py` | GB/T 1800.2 & GB/T 1804 精度标准与材料签审、B-rep 分类与制造尺寸抽取、3-2-1 基准/GD&T 与 A3 防重叠布局 |
| `src/drawing/production_drawing.py` / `dxf_drawing.py` | 真实 OCC `A-A` 剖视、A3 零件图与多件装配图 PDF 渲染、8 图层 AutoCAD DXF R12 导出与自检 |
| `src/core/occ_kinematics_gcs.py` / `occ_mechanism_sim.py` | SciPy SE(3) 3D 刚体闭环几何约束求解器（7 类运动副/齿轮耦合）+ OpenCASCADE 全周期 3D 布尔碰撞扫掠与 6-DOF 动画引擎 |
| `src/core/occ_topology_opt.py` | 3D `HEX8` SIMP 轻量拓扑优化、外部 `.STEP` 体素化、0/1 实模二值 FEA 物理复核与 OpenCASCADE 合并盒体水密 `.STEP` 重构引擎 |
| `src/api/router_*.py` + `web/workbench/index.html` | 模块化 FastAPI 路由包（`router_occ_cad` / `router_manufacturing` / `router_workspace` / `router_case_language` + `runtime_bridge`）与外置 HTML 控制台模板 |
| `src/core/parametric_equations.py` / `occ_direct_edit.py` | AST 安全沙箱零件与装配级全局参数方程求解器 + 任意 `.STEP` 选面/选边直接 3D 建模引擎（打孔/拉伸/挖槽/圆角/倒角/改孔径） |
| `src/core/vector_drawing_parser.py` | 零 LLM 原生 ASCII/GBK `.DXF` 与矢量 `.PDF` 几何读取器（`aimr.vector_drawing_ir.v1`）与确定性离线 2D→3D 重建 |
| `src/core/mcp_cad_engine.py` / `tools/mcp_server.py` | 工业级纯开源 CAD + CAE MCP v2 服务（19 工具 / 5 资源 / 3 Prompt、路径沙箱与 fd-1 协议帧隔离） |
| `web/workbench/*.js` | 零 CDN UMD 前端交互模块（含 WebGL 3D 视窗、B-rep 射线选面选边与参数联动 `interactive-cad.js`、干涉红区高亮、2× 高清截图与图纸回执） |

---

## 4. 代码与工程规范 / Engineering Standards

1. **零外链零 CDN**：所有前端模块（`web/workbench/*.js`）采用 UMD 格式，禁止依赖外部 CDN，便于离线车间使用与 Node 单元测试。
2. **严格路径沙箱**：任何读写文件的接口必须通过 `factory_release_pack.resolve_safe_artifact()` 或 `app_paths.allowed_artifact_roots()` 校验，禁止路径穿越。
3. **诚实工程判据**：绝不虚报建模通过、绝不伪造物理尺寸或公差带、绝不静默跳过收敛门控；当输入无解或超范围时须返回清晰中文诊断。
4. **隐私与安全**：禁止向仓库提交 `.env`、`settings.bin`、个人本机绝对路径、客户图纸或 API Key。

---

## 5. 开源协议 / License Agreement

本项目采用 **GNU General Public License v3.0 ([LICENSE](LICENSE))**。提交 Pull Request 即表示你同意将贡献的代码以 GPL-3.0 协议向社区开放。
