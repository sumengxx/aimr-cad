# Changelog · 版本变更日志

All notable changes to **AI Modeling Robot (AIMR)** are documented in this file.

---

## [Plugin 1.9.0] - 2027-01-03 — 43 MCP 工具里程碑：16 类工业传动标准件族 / 精确 B-Rep 3×3 惯性张量与 ROS URDF & MuJoCo 导出 / 零 CDN 交互式 3D WebGL 有限元动画 HTML / STEP AP242 语义 PMI & ISO 1101 形位公差 / OCC 环形圆角防误杀修复

### Added — 全部路线图闭环清空 + 2 个全新零 COM MCP 工具（`--profile open` 32 → **34** 工具，`--profile full` 41 → **43** 工具）
- **1. 工业传动 COTS 标准件库扩容至 16 大族（`src/core/cots_transmission_parts.py`, `src/core/cots_standard_parts.py`）**：
  - 在 `generate_cots_standard_part` 中新增 4 类真实 3D 水密（`bodies=1, warnings=[]`）传动标准件：
    - `helical_gear`（GB/T 1357 渐开线斜齿轮：3 截面平滑 $C^1$ 螺旋扭转放样，支持法向模数 $m_n$、螺旋角 $\beta$、`RH`/`LH` 旋向与键槽）；
    - `bevel_gear`（GB/T 12368 90° 轴交角直齿锥齿轮：按传动比 $z_1:z_2$ 精确计算分锥角 $\delta = \arctan(z_1/z_2)$，大小端渐开线锥面放样 + 后置轮毂与键槽）；
    - `timing_pulley`（ISO 13050 / HTD 同步带轮：支持 `GT2` / `3M` / `5M` / `8M` 齿形、双侧挡边、轮毂与径向紧定螺钉孔）；
    - `shaft_coupling`（支持 `GB/T 5272` 三爪梅花弹性联轴器 `jaw` 与 `GB/T 5843` 止口凸缘刚性联轴器 `rigid_flange`，含键槽、紧定螺钉/螺栓孔圆周阵）。
- **2. MCP 工具 #42 `analyze_mass_properties_and_urdf` — 精确 B-Rep 质量惯性张量与机器人仿真 XML 导出（`src/core/mass_properties_urdf.py`, `src/core/mcp_cad_engine.py`）**：
  - 直接通过 OpenCASCADE 精确曲面积分计算任意单件或多材料装配 `.STEP` 的体积、表面积、质心、关于质心与世界原点的完整 3×3 对称惯性张量（`kg·mm²` 与 SI `kg·m²`）、特征值分解主转动惯量 $I_1 \le I_2 \le I_3$、右手主轴系与单位四元数 $(w,x,y,z)$、回转半径及多材料平行轴定理（Steiner Theorem）聚合；
  - 内置物理有效性门禁（对称正定 SPD 与三角不等式检验）与防瞎猜材料红线（拒绝未知合金名），一键输出即贴即用的 **ROS URDF (`<inertial>` / `<link>`)** 与 **MuJoCo MJCF (`<inertial>`)** XML。
- **3. 零 CDN 交互式 3D WebGL 有限元应力云图与动态变形 HTML 导出器（`src/core/occ_html_viewer.py`, `src/core/assembly_fea_engine.py`, `src/core/mcp_cad_engine.py`）**：
  - `run_fea_c3d10` 与 `run_assembly_fea_c3d10` 同步新增 `render_interactive_html=true`：导出单个自包含离线 WebGL 1.0 `.html`（零外部 CDN、Base64 Float32 缓冲、GPU 顶点着色器实时变形 `aPos + aDisp * uScale`），内置 Turbo Von Mises 应力 / Plasma 位移标量场切换、变形放大倍率滑块、谐波脉动播放/暂停、未变形透明线框叠加、X/Y/Z 实时片元剖切面与一键 PNG 截图。
- **4. MCP 工具 #43 `annotate_step_pmi_gdt` — STEP AP242 语义 PMI / ISO 1101 形位公差标注与 CMM 检测计划（`src/core/step_pmi_gdt.py`, `src/core/mcp_cad_engine.py`）**：
  - 自动解析 `.STEP` 真实 B-rep 平面/内外圆柱特征面，按语义选择器（`z_min`、`largest_bore`、`bore_d=10`、`x_min` 等）绑定 A/B/C 基准与 12 类 ISO 1101 / GB/T 1182 形位公差；
  - 强制执行 ISO 1101 规则校验（形状公差如平面度/圆柱度严禁挂接基准），精确计算 MMC/LMC 补偿公差与最大实体实效边界（Virtual Condition），输出升级为 AP242 Schema 头并内嵌 `/* AIMR_AP242_PMI_BEGIN ... */` 语义块的 `.step`、CMM 三坐标检测计划 JSON 及前景防遮挡 3D PMI 标注图 PNG。

### Fixed
- **修复 OpenCASCADE 环形圆角 `exploded_fillet_bbox` 误拒与 Workbench CI 回归（`src/core/occ_builder.py`, `tests/test_workbench_topology_and_arch.py`）**：
  - `_commit_new_vols` 新增 `_sampled_surface_bbox()`（5×5 UV 真实曲面点采样）：当 OpenCASCADE NURBS 控制多边形粗包围盒（如环形圆角 `R / cos(π/8) = 1.0824·R`）超限但真实评估曲面未外扩时不再误判为飞点圆角；同步解除 `test_workbench_topology_and_arch.py` 对旧版 24 工具数的硬编码，恢复全量 Workbench + Plugin 双 CI 100% 绿灯。
- **新增跨平台端到端回归测试（`tests/test_v190_drivetrain_inertia_fea_html_and_pmi.py`, `.github/workflows/plugin-ci.yml`）**：
  - 完整覆盖 4 类新传动标准件、解析圆柱惯性张量与 URDF/MuJoCo 校验、单件/多材料交互式 WebGL FEA HTML（含 `node --check` 零语法错误验证）及 AP242 PMI/ISO 1101 校验并纳入 Ubuntu + Windows 双平台 CI。

---

## [Plugin 1.8.1] - 2027-01-02 — DeepSeek Harness (`DSH`) 原生一键接入 + 国内 PyPI 镜像加速支持

### Added
- **DeepSeek Harness (`DSH` / `dsh-desktop`) 原生 `--target dsh` 支持（`tools/install_agent_plugin.py`, `install.ps1`, `install.sh`）**：
  - 自动复制 3 套渐进式机械工程技能至 `~/.dsh/skills/`（支持 `DSH_HOME` 环境变量与 `--dest` 自定义目录），并将 7 条防瞎猜工程红线同步写入 `~/.dsh/AIMR_CAD_RULES.md`；
  - 新增 `format_dsh_cordis_patch_yaml()` 与 `_merge_dsh_cordis_patch_yaml()`：使用单引号 Windows 反斜杠安全 YAML 格式生成 `@deepseek-ai/dsh-mcp-client`（`transport: stdio`）插件块，以托管标记（`# >>> aimr-cad-mcp >>> ... # <<< aimr-cad-mcp <<<`）幂等安全合并至 `~/.dsh/cordis.patch.yml` 以及已存在的 `profiles/desktop`、`profiles/web` 配置（`--dsh-profile auto|global|desktop|web`），修改前自动生成 `.bak` 备份且保留用户原有其他 DSH 插件；
  - 支持 `--upgrade` 自动识别并保留历史 `AIMR_USER_WORKSPACE`，并在 `--target print` 输出中同步返回即粘即用的 `dsh_cordis_patch_yml` 片段。
- **一键脚本新增国内 PyPI 镜像源加速参数（`install.ps1`, `install.sh`）**：
  - 新增 `AIMR_PIP_INDEX_URL`（及 `-PipIndexUrl` / `--pip-index-url`），国内用户可一行搭配清华镜像（`https://pypi.tuna.tsinghua.edu.cn/simple`）极速完成全栈依赖安装；同步在 `README_CN.md` / `README.md` / `plugin/README.md` 补充 **DeepSeek DSH** 与 **Cherry Studio + DeepSeek API** 接入指南。
- **自动化回归测试覆盖（`tests/test_agent_plugin_packaging.py`）**：
  - 新增 `test_installer_deepseek_dsh_target_and_idempotent_cordis_merge`（覆盖 dry-run、多 profile 合并、`.bak` 备份、原有插件保留、PyYAML 结构校验、幂等二次更新与 `--upgrade` 工作区保留）并将 `README_CN.md` 纳入隐私零泄漏扫描。

---

## [Plugin 1.8.0] - 2027-01-02 — 41 MCP 工具里程碑：多材料共形绑定装配体 C3D10 FEA / 3D 射线壁厚热力图 / ISO 6336·ISO 281·Goodman 疲劳·螺旋弹簧校核 / 零字体依赖 3D 刻字凸字 / 四面带释放槽钣金盒体展开 / 外部 STEP 自动特征识别与多体拆解

### Added — 2 波 6 项跨平台零 COM 重磅工程能力（`--profile open` 28 → **32** 工具，`--profile full` 37 → **41** 工具）
- **1. MCP 工具 #38 `analyze_drivetrain_and_fatigue` — 机械传动、轴承寿命、高周疲劳与弹簧全能计算引擎（`src/core/drivetrain_and_fatigue_calc.py`）**：
  - `mode="gear_iso6336"`：ISO 6336 / GB/T 3480 外啮合直齿与斜齿轮齿面接触（$\sigma_H / S_H$）与齿根弯曲（$\sigma_F / S_F$）强度校核，含端面/轴向重合度、弹性系数 $Z_E$ 与不根切齿数预警；
  - `mode="bearing_iso281"`：内置 24 种常用深沟球/角接触/圆锥滚子轴承（`6000–6308`、`7204–7206`、`30204–30208`），精确计算 ISO 281 当量动载荷 $P = X F_r + Y F_a$、静安全系数 $S_0$、额定寿命 $L_{10} / L_{10h}$ 与可靠度修正 $a_1$（支持自定义 $C/C_0$ 与滚子指数 $p=10/3$）；
  - `mode="fatigue_goodman"`：Marin 修正系数（$k_a \sim k_e$）+ Neuber 缺口敏感度 $K_f$ + Modified Goodman / Gerber / Soderberg / Langer 屈服安全系数与 Basquin 有限寿命循环次数 $N$ 预测；
  - `mode="helical_spring"`：螺旋压缩弹簧刚度 $k$、Wahl 曲率修正切应力 $\tau_{\max}$、并紧高度 $L_s$、高径比失稳校核与一阶喘振固有频率计算。
- **2. MCP 工具 #39 `analyze_wall_thickness` — 3D 射线全表面壁厚分布扫描与 2×2 红绿灯热力图（`src/core/wall_thickness_analyzer.py`）**：
  - 基于 OpenCASCADE 逐面 `isInside` 严格外法向校验 + 向量化 Möller–Trumbore 向内射线与对向法向滤波，精准定位 CNC / 注塑 / 压铸 / 3D 打印 / 钣金 5 大工艺的薄壁与过厚热节区；
  - 输出面积加权 `min / P01 / P05 / median / P95 / max`、超标面积占比、Top-5 空间分离最薄热点 3D `(x, y, z)` 坐标与 2×2 像素级 Z-Buffer 彩色壁厚热力图 PNG（薄壁高危区高亮告警红，达标壁厚呈现绿/青/蓝）。
- **3. MCP 工具 #40 `run_assembly_fea_c3d10` — 多材料共形绑定装配体 3D C3D10 热弹+模态有限元（`src/core/assembly_fea_engine.py`）**：
  - 纯开源零 COM 对 2~12 个贴合接触 `.STEP` 组件执行 `gmsh.model.occ.fragment` 生成共享节点共形 C3D10 网格（真实 $C^0$ 绑定界面、零罚刚度失真）+ 连通图间隙防呆守卫 + 负雅可比保协调清零；
  - 支持每件独立分配材料（`Q235B` / `45_QT` / `40Cr_QT` / `304` / `6061_T6` / `7075_T6` / `HT250` / `C360_Brass` / `Ti6Al4V` / `POM` 或自定义参数）、异种材料热膨胀失配热应力（`40Cr_QT + 6061_T6` 双金属热压杆实测自由度残差 `2.51e-15`、单次求解 `0.75 s`、精确识别铝合金为最薄弱主控件 `governing_part_id`）、多材料一致质量模态频率及 2×2 装配体 Von Mises 应力与变形云图 PNG。
- **4. Schema v2 特征 #24 `op: "engrave_text"` — 零字体依赖 3D 矢量刻字（阴刻）与凸字（阳刻）（`src/core/text_engraver.py`, `src/core/schema.py`, `src/core/occ_builder.py`）**：
  - 内置 CNC / ISO 3098 工程块体矢量字库（`A-Z`、`0-9`、`-`、`_`、`.`、`/`、`:`、`+`、`=`、`#`、`Ø`、`×`、`→`、`↑` 等，跨 Windows/Linux/macOS 零 `.ttf` 依赖），采用单字先 2D 平面布尔合并再拉伸的零碎面管线，并同步优化 `occ_builder` 高面数平面外法向提取（提速 `100×`），在任意基准面或 `on` 实体表面生成水密单实体 3D 铭牌刻字与浮雕凸字。
- **5. `sheet_metal_base` 四面折弯钣金盒体（`box_flanges`）+ 转角释放槽 + 1:1 十字形激光展开 DXF（`src/core/schema.py`, `src/core/compiler.py`, `src/core/occ_builder.py`）**：
  - 支持 `north` / `south` / `east` / `west` 任意 1~4 面独立高度 90° 圆柱折弯、转角焊接激光缝（`corner_gap`）与圆形弯角止裂释放孔（`corner_relief_r`），3D 生成单一水密实体（实测 `100×80×25 mm` 四面盒精确零偏差），同步输出精确 K 因子中性层 1:1 十字形 4 图层展开 DXF（`OUTER_CONTOUR`、`CORNER_RELIEFS`、`BEND_LINES`、`BEND_NOTES`）。
- **6. MCP 工具 #41 `recognize_step_features` — 外部 STEP 自动特征识别（AFR）与多体装配体拆解器（`src/core/step_feature_recognizer.py`, `src/core/mcp_cad_engine.py`）**：
  - 解析式 B-rep 拓扑扫描任意单件或多体 `.STEP`：自动配对同轴沉头孔（`counterbore_hole`）、锪锥孔（`countersink_hole`）、通孔/盲孔，自动拟合聚类螺栓孔圆周阵列（`bolt_circle_pcd`：`N×Ød`、PCD 直径、均布角度）与直线孔阵，提取阶梯轴各轴段直径与长度明细表；
  - 多体装配 STEP 自动生成两两接触/干涉矩阵（`touching_or_mated` / `overlapping` / `near_clearance`），开启 `split_bodies=true` 一键无损拆解导出各零件独立 `.STEP` 文件与 SHA-256 清单。
- **跨平台自动化回归测试扩展（`.github/workflows/plugin-ci.yml`）**：
  - 新增 `tests/test_v180_wave1_asm_fea_wall_drivetrain.py` 与 `tests/test_v180_wave2_engrave_box_and_afr.py` 并纳入 Ubuntu + Windows 双平台 CI 矩阵，同步升级 `cad-gb-standards-and-verify` 技能手册、`aimr://spec/schema-v2` 资源及 `tools/mcp_smoke_client.py`。

---

## [Plugin 1.7.1] - 2027-01-02 — 三大工业机械系统实战（125 实例）沉淀的 6 项内核加固与技能手册升级

### Fixed & Improved — 源自冲床（40 件）/ 16 MPa 齿轮泵（33 件）/ 双导轨 1610 精密直线滑台（52 件）全闭环实战挖出的 6 项真实摩擦点
- **1. `op: "hole"` 原生支持负向 `start_offset`（`src/core/schema.py`）**：
  - 解除 Schema v2 对无倾斜基准面孔特征（`front` / `top` / `right` 的通孔、盲孔、螺纹孔、沉头孔）负向 `start_offset` 的阻断，与 `extrude` / `cut(from_plane=True)` 保持统一坐标系体验。
- **2. `DISJOINT_MERGED_BODY` 升级为完整特征连通图判定（`src/core/compiler.py`）**：
  - 用 Union-Find 全图连通分量检查取代旧版“仅检查前置特征”增量判定：两端凸台 + 后置桥接梁（如连杆 `BIG_END + SMALL_END + SHANK_BEAM`）不再误报断层，同时对真正悬空的 `merge: true` 特征与 `import_step(mode="cut")` 保持 100% 严格拦截。
- **3. S10 单缝旋转解析圆柱扩展至全部 `op: "helix"`（含 `add` 与 `cut`）+ 多圈自适应截面密度（`src/core/occ_builder.py`）**：
  - 增材螺旋筋/外螺纹（`mode="add"`）同步获得 `+0.42 rad` 单缝解析圆柱避缝保护；`11~16` 圈长螺旋采用自适应截面步距（`steps_per_rev = 24`）显著加快 STEP 导出与 Gmsh 网格划分。
- **4. `estimate_cnc_manufacturing` 修复 Gmsh `'BSpline surface'` 曲面识别并新增非块料工艺推荐（`src/core/cnc_cost_planner.py`）**：
  - 修复 Gmsh 返回 `'BSpline surface'`（含空格）导致的 B-Spline 自由曲面面积漏计；新增 3 类非块料几何自动识别（`COTS_BEARING_BALL` 精密钢球、`CNC_SPRING_COILING` 螺旋绕丝弹簧、`CNC_TUBE_BENDING` 空间折弯空心管路），输出 `alternative_process_advisory` 并在 `dfc_recommendations` 顶部提示降本工艺。
- **5. 工程材料库补齐 `C360` 易切黄铜（`8500 kg/m³`）与 `POM` 聚甲醛/赛钢（`1410 kg/m³`）（`src/core/manufacturing_primitives.py`）**：
  - 装配体、GB/T A3 明细表及发版包 BOM 自动计算铜套/螺母与聚甲醛缓冲块真实重量，同时严格维持 `H62` / `TC4` / `316L` / `Inconel` / `PEEK` 等非内置牌号红线（绝不静默降级）。
- **6. 工厂发版包 `build_factory_release_pack` 智能豁免多体装配/COTS 标准件误阻断 + 新增可选 `07_Interactive_3D_and_Visual_QA/` 目录（`src/core/factory_release_pack.py`, `src/core/mcp_cad_engine.py`）**：
  - 自动豁免多体总装 `.STEP`（`MULTI_BODY_ASSEMBLY_STEP`）与国标外购件 `.STEP`（`COTS_PURCHASED_HARDWARE`）触发虚假 `DFM_BLOCKED`，单件残次模型仍严格拦截；显式 `artifact_paths` 支持归档 `.html` / `.png` / `.glb` / `.3mf` 交互式 3D 与视觉质检产物至 `07_Interactive_3D_and_Visual_QA/` 并纳入独立 SHA-256 与文件头验包。
- **新增三大工业系统实战技能手册与跨平台回归套件**：
  - 新增 [plugin/skills/cad-editable-assembly/references/03_industrial_system_trilogy_playbook.md](plugin/skills/cad-editable-assembly/references/03_industrial_system_trilogy_playbook.md) 与 `tests/test_v171_trilogy_kernel_upgrades.py`（已接入 Ubuntu + Windows 双平台 CI）。

---

## [Plugin 1.7.0] - 2027-01-02 — 37 MCP 工具里程碑：多物理场可视化 C3D10 FEA / 3D CAD 精确差异对比 / ISO 公差链与 VDI 2230 螺栓校核 / 空间多弯空心管扫掠 / 零 CDN 交互式 3D HTML 浏览器 / B-rep CNC 工艺与阶梯成本核算 / `op: "import_step"` 混合毛坯与一键模具型腔

### Added — 7 项跨平台零 COM 工程硬核能力（`--profile open` 24 → **28** 工具，`--profile full` 33 → **37** 工具）
- **1. 多物理场可视化 3D C3D10 有限元升级（`run_fea_c3d10` v2，`src/core/workbench_fea_engine.py`, `src/core/mcp_cad_engine.py`）**：
  - 新增多面固定 `fixed_faces`、真实圆柱孔壁简支/固支 `fixed_bores`（`select_bore_wall_nodes`）、分布纯扭矩 `torque_nm`（`_apply_distributed_torque`，静力平衡残差 `~5.96e-13`）、精确二阶 C3D10 热弹性应力耦合 `delta_temp_c` + `cte_per_c`（`F_th = ∫ B^T D ε_0 dV` 与 `σ = D(ε - ε_0)`，热压杆解析解吻合度 `241.3 vs 242.7 MPa`）；
  - 新增 2 级网格收敛性自动复核 `verify_convergence=true`（实测夹爪双 Ø8 孔支承工况位移差 `0.47%`、应力差 `1.85%`），以及零 GPU / 零 COM 的 2×2 像素级 Z-Buffer Von Mises 彩色应力云图 + 放大变形对照 PNG 输出（`render_stress_png=true`）。
- **2. 精确 3D B-rep CAD 版本对比工具（MCP 工具 #34 `occ_compare_steps`，`src/core/occ_step_diff.py`）**：
  - "Git Diff for 3D CAD"：基于 OpenCASCADE 精确三维布尔运算计算 Rev A vs Rev B 的 `added` / `removed` / `common` 体积与 3D IoU，结合向量化双向精确点到三角形表面 Hausdorff / P99 / RMS 偏差与红/绿/灰四视图可视化差异 PNG（实测 Model Mania 2025 Phase-1 → Phase-2 ECO：`C2×45°` 倒角 Hausdorff = `1.41421 mm = √2` 理论真值，`IoU = 99.834%`）。
- **3. 机械公差配合、公差叠加与 VDI 2230 螺栓联接计算器（MCP 工具 #35 `analyze_tolerance_and_joint`，`src/core/tolerance_and_joint_calc.py`）**：
  - `mode="iso_fit"`：精确 ISO 286-2 / GB/T 1800.2-2020 孔轴配合查表（如 `Ø45 H7/k6 → [-18, +23] μm`）；
  - `mode="tolerance_stackup"`：极值法 Worst-Case + RSS 3σ + 100,000 次蒙特卡洛统计（`Cp / Cpk / DPMO`）与各环节方差敏感度排名；
  - `mode="bolted_joint"`：VDI 2230 / ISO 898-1 紧固件校核（`M3–M36`、`4.8–12.9 / A2-70 / A4-80`），覆盖推荐拧紧力矩、预紧力、屈服、结合面防分离、防滑移及支承面压应力全项安全系数。
- **4. 3D 空间多弯空心管自动切弧扫掠（`src/core/sweep_geometry.py`）**：
  - Schema v2 `op: "sweep"` 支持空间三维折线快捷语法 `path: {"points": [[x,y,z], ...], "bend_radius": R}` + `wall_thickness`，自动展开为 $C^1$ 相切三维直线 + 三点圆弧路径（实测 4 弯空间空心液压管 + 4 孔法兰单实体 0 警告，体积误差 `< 0.5%`）。
- **5. 单文件 100% 离线零 CDN WebGL 3D 交互浏览器导出（MCP 工具 #36 `export_interactive_3d_html`，`src/core/occ_html_viewer.py`）**：
  - 一键将任意 `.STEP/.STP`（单件或多体装配）、`.assembly.mesh.json` 或 `.mechanism.mesh.json` 导出为单个自包含离线 `.html`（内联纯 WebGL 着色器 + Base64 浮点网格，零外部网络请求），内置 60FPS 旋转缩放、X/Y/Z 实时片元着色器剖切面、装配爆炸图滑块、6-DOF 机构动画播放/暂停/来回/帧拖动、零件树显隐与一键 PNG 截图（已实测 6-DOF 夹爪 12 帧运动动画 `927 KB` 与 33 实例抓手装配体 `48,106` 三角面，`node --check` 零语法错误）。
- **6. 基于真实 B-rep 的 CNC 工艺规划与阶梯成本核算器（MCP 工具 #37 `estimate_cnc_manufacturing`，`src/core/cnc_cost_planner.py`）**：
  - 直接解析 `.STEP` 曲面类型占比、主曲率最小内圆角、斜孔轴向与真倾斜面（自动豁免 2.5D 垂直轮廓侧壁防误判 5 轴），自动分类 `2-Axis CNC Turning` / `3-Axis Milling` / `3+2 Indexed / 5-Axis`、装夹数、毛坯规格、Buy-to-Fly 去料比、粗/精/钻孔工时、1/10/100/1000 件工程规划级单价（USD/CNY）与几何驱动 DFC 降本建议。
- **7. Schema v2 特征 #23 `op: "import_step"` — 外购件/毛坯二次机加 & 一键模具型腔布尔（`src/core/schema.py`, `src/core/feature_layering.py`, `src/core/compiler.py`, `src/core/occ_builder.py`）**：
  - 支持在参数化特征树内直接导入受控 `.STEP` 实体并应用 `scale` / `rot_deg` / `pos_mm` 与 `mode: "add" | "cut" | "intersect"`，双重路径穿越沙箱校验（已实测 `03_Jaw.step` 二次加凸台打孔与一键注塑下模型腔布尔减，单实体体积守恒误差 **`0.00 mm³`**）。
- **双平台自动化回归测试扩展（`.github/workflows/plugin-ci.yml`）**：
  - 新增 `tests/test_v170_multiphysics_diff_tolerance_and_3d_pipe.py` 与 `tests/test_v170_wave2_html_cnc_and_import_step.py` 纳入 Ubuntu + Windows 跨平台 CI 矩阵，并同步更新 `cad-gb-standards-and-verify` 技能手册与 `aimr://spec/schema-v2` 资源目录。

---

## [Plugin 1.6.3] - 2027-01-02 — OCC 擦边圆角防爆与孤儿面回滚 / C3D10 二阶曲面网格负雅可比清零 / A3 装配图 BOM 计数修复

### Fixed & Improved — 基于三类极限新题型盲测（3D 正交相交分叉 U 型接头、四口 90° 扫掠铸钢阀体、33 实例双闭环平行连杆夹爪）沉淀的 3 项内核加固
- **OpenCASCADE B-rep 擦边圆角防爆守卫与 2D 孤儿面自动回滚（`src/core/occ_builder.py`）**：
  - 在 `_commit_new_vols` 中新增 `exploded_fillet_bbox` 包围盒膨胀守卫：当贴边/尖角处的 OCC BSpline 圆角发生几何飞点（包围盒单轴膨胀超过 `max(0.5, 0.35 * r)`）时自动拒收该圆角，杜绝畸形曲面卡死后续网格划分；
  - 新增 `_snapshot_occ_2d()` 与 `_rollback_new_vols()`：回滚被拒圆角时同步清理新产生的损坏 2D 孤儿面，避免 `Could not fix wire in surface` 污染后续 `occ.synchronize()` 与下游特征；
  - 经四口 90° 扫掠铸钢供液阀体全圆角实测验证：`0` 警告导出 `11,780` STEP 实体，实测体积与图纸标称真值偏差仅 **`+0.050%`**。
- **C3D10 二阶曲面四面体负雅可比保协调清零（`src/core/workbench_fea_engine.py`, `src/core/mcp_cad_engine.py`）**：
  - 新增纯 NumPy 保协调局部中边松弛器 `_untangle_curved_tet10_nodes()`：在 `mesh_geometry_in_memory` 中同步检查 4 点刚度与 14 点 Keast 一致质量全部 18 个高斯积分点，仅对 `detJ <= 0` 或 `detJ < 0.05·det_lin` 的畸变曲面单元分步松弛共享中边节点（角点不动、共享边 100% $C^0$ 协调、健康曲面单元原封不动，耗时 <70 ms，彻底规避 Gmsh 原生 `HighOrder` 弹性优化器卡死风险）；
  - 实测全 R2 倒圆分叉接头（`20 → 0`）与 6 MPa 内腔液压铸钢阀体（`44 → 0`）双双清零负雅可比且保持 `~1e-12` 级力学平衡误差；`run_fea_c3d10` 同步返回 `high_order_untangle` 审计摘要。
- **GB/T 14689 A3 装配图 MCP 返回字段补齐（`src/core/mcp_cad_engine.py`）**：
  - 修复 `render_gb_drawing(mode="assembly")` 返回 JSON 中 `bom_count` 恒为 `0` 的键名错读（改读 `bom_row_count` / `bom_rows`），并同步透出 `total_part_instances` 与 `balloon_count`（已通过 11 种 / 33 实例平行连杆夹爪全行程无干涉装配 + A3 爆炸图总装出图实测验收）。
- **跨平台零 COM 回归测试接入双平台 CI（`tests/test_v163_fillet_guard_c3d10_untangle_and_asm_bom.py`, `.github/workflows/plugin-ci.yml`）**：
  - 新增 4 项端到端回归测试覆盖全部三项内核加固并纳入 Ubuntu + Windows 自动化测试矩阵。

---

## [Plugin 1.6.2] - 2026-12-29 — 原生 SolidWorks 斜基准面跨内核一致度根治 + `solidworks_edit_part` 后台异步模式 + 中英文旗舰首页文档升级

### Fixed & Improved — 基于高难多壁厚穹顶斜孔零件实机闭环验证落地的 3 项核心升级
- **原生 SolidWorks `op: "angled"` 跨内核 Rodrigues 精确对齐（`src/core/api_functions.py`, `src/core/builder.py`）**：
  - 修复偏置斜基准面（`create_angled_plane_at` / `angled_feature`）在 SolidWorks 与 OpenCASCADE 之间的三大坐标/方向分歧：自动按 Rodrigues 目标法向校验 `CreatePlaneAtAngle2` 正负旋转侧（剔除错误侧候选平面与空草图）、通过 `ModelToSketchXform` 精确投影世界坐标消除 SolidWorks 草图原点投影偏移、按 `dot(sw_normal, target_normal)` 自动对齐 `FeatureCut3` / `FeatureExtrusion3` 方向并支持可选 3D `origin`；
  - 经 17 特征复杂不等壁厚穹顶壳体（含 4/6/10 mm 壁厚、内回转切球腔、双 60° 径向槽与 30° 斜沉孔）实机 SolidWorks 2024 验收：`12/12` 关键检查 + 只读重开全绿，与 OpenCASCADE 体积偏差仅 **`0.0014%`（14 ppm）**。
- **`solidworks_edit_part` 新增 `async_mode=true` 后台异步执行与 `mode="status"` 零 COM 验收回读（`src/core/solidworks_agent_mcp.py`, `src/core/solidworks_native_edit.py`）**：
  - 支持将多步在位改参 + 全采样圆角验证 + STEP 导出 + 只读重开托管至后台隔离进程，并支持以 `mode="status", run_id=...` 轮询进度或从客户端同步超时中直接无损恢复验收结果；
  - 经 SolidWorks 2024 实机验证三连变更（`edit_cut_depth` 原位改斜沉孔深 + 4 边 `R3.0` 圆角 12 采样点主曲率复核 + 2 边 `C2.0` 倒角 + 原生 STEP 导出与只读重开全绿，`source_unchanged = true`）。
- **旗舰中英文双语仓库首页与实拍图床上线（`README.md`, `README_CN.md`, `assets/showcase/`）**：
  - 重构国际高星开源风格 `README.md` 与完整中文镜像 `README_CN.md`，内置 49 实例工业齿轮减速器 3D 剖切图与 GB/T 14689 A3 装配总图、Mermaid 双核架构图、10 秒零配置试玩提示词与折叠式 33 工具总览。
- **跨平台零 COM 回归测试接入双平台 CI（`tests/test_v162_angled_parity_and_async_edit.py`, `.github/workflows/plugin-ci.yml`）**：
  - 覆盖全部 6 组 `(base_plane, tilt_axis)` Rodrigues 校验、错误侧平面淘汰、偏移草图原点反投影、反转法向切除方向对齐以及 `solidworks_edit_part` 异步全生命周期与超时恢复。

---

## [Plugin 1.6.1] - 2026-12-28 — 工业装配体压测 4 项修复与体验强化（DFM 别名对齐 / A3 装配图 BOM 合行与 28 球标 / 3D 预览自适应长标题 / 128 实例装配上限）

### Fixed & Improved — 基于 49 实例单级斜/直齿轮减速器全链路压测落地的 4 项修复
- **`dfm_audit_part` 工艺枚举对齐与常用别名兼容（`src/validation/dfm_audit.py`, `src/core/mcp_cad_engine.py`）**：
  - 新增 `PROCESS_ALIASES` 与 `normalize_process_name()`，全面兼容 `turning → shaft_bearing`、`injection_molding` / `casting → casting_molding`、`additive_3dp → fdm_3d_print`、`cnc_milling → cnc_machining`；
  - 同步对齐 MCP 工具 schema 文档，并在传入未知工艺名时返回结构化 `isError=True` 与支持列表，消除未捕获 `ValueError`。
- **GB/T 14689 A3 装配图同件 BOM 自动合并、材料列精简与 28 项球标覆盖（`src/drawing/production_drawing.py`, `src/core/occ_assembly.py`）**：
  - 装配体零件记录保留 `source_step_file` / `sku` / `drawing_no`；明细表自动按图号、共享 STEP 文件或剥离实例位置后缀（如 `#1`、`(Input -Y)`）合并同件数量与总重，自动提取 `GBX-01` / `COTS-10` 零件代号、拓宽零件名称列并精简材料列括号国标号消除截断；
  - 爆炸图序号球标由 18 项扩展至顶/右/左三边分布的 **28** 项独立件全覆盖。
- **零 COM 3D 预览图超长标题自适应缩放与双行折行（`src/core/occ_step_preview.py`）**：
  - 新增 `_fit_figure_header()` 按画布宽度与中英文字符视觉宽度自动缩放字号或双行换行并联动 `top` 边距，彻底杜绝页眉左右裁切。
- **纯开源 3D 装配实例上限翻倍提升（`src/core/occ_assembly.py`）**：
  - 将 `_MAX_ASSEMBLY_PARTS` 从 `48` 提升至 **`128`**，完整覆盖含数十颗端盖/法兰紧固件的工业级多件总成（已实测 49 实例 / 100,829 STEP 实体单级直齿圆柱齿轮减速器 0 静态干涉 + 360° 11 工位齿轮 2:1 联动啮合 0 碰撞）。
- **回归测试接入双平台 CI（`tests/test_v161_industrial_assembly_fixes.py`, `.github/workflows/plugin-ci.yml`）**：
  - 覆盖全部 4 项修复并纳入 Ubuntu + Windows 跨平台零 COM 自动化测试矩阵。

---

## [Plugin 1.6.0] - 2026-12-28 — 原生 SolidWorks 受守卫在位局部改参/补圆角倒角工具 (`solidworks_edit_part`)

### Added — 原生 `.SLDPRT` 在位局部编辑与三段守卫闭环 (`src/core/solidworks_native_edit.py`, `src/core/solidworks_agent_mcp.py`, `tools/mcp_server.py`)
- **新增受守卫 MCP 工具 `solidworks_edit_part`（`--profile solidworks` 升级至 9 工具，`--profile full` 升级至 33 工具 / 10 资源）**：
  - **三模式全守卫闭环**：`preflight`（纯离线零 COM 校验操作清单、源 `.SLDPRT` 哈希与可选 `requirements_file` 并签发密码学 `preflight_sha256`）→ `inspect`（受守卫只读体检，返回完整原生特征树、全部命名尺寸参数 `D1@Sketch1` 及锐边坐标清单 `points_mm`）→ `apply`（隔离工作进程 `--_edit-worker` 在独立副本上原地修改、`new_part_calls = 0` 不破坏原件与上游特征 ID，保存新 `.SLDPRT` 与可选 `.STEP`，强制执行只读重开验收 `OpenDoc6(..., 3)` 与 SHA-256 一致性核对）；
  - **四类高频工程编辑算子**：`edit_cut_depth`（原地改盲切深度 + 失败自动回滚）、`edit_dimension`（严格核对 `expected_before_mm` 原值后改参 + 失败自动回滚）、`add_fillet`（支持 `all_sharp` / `selected_edges` / `surface_edges` + 可选 `fallback_per_edge=true` 逐边容错且诚实报告失败边 + 独立主曲率半径验证）、`add_chamfer`（支持角度-距离与双距离非对称倒角）；
  - **进程与安全守卫同步升级（`src/core/native_session_guard.py`）**：将 `--_edit-worker` 纳入并发原生工作进程隔离围栏，杜绝多进程并行撞击 SolidWorks COM；新增 MCP 资源 `aimr://solidworks/edit-guide` 与跨平台零 COM 回归测试 `tests/test_workbench_v160_solidworks_edit.py` 并接入双平台 CI。

---

## [Plugin 1.5.0] - 2026-12-28 — 零 COM 3D 工作室渲染自检 + `.glb`/`.3mf` 交付 + 跨平台纯开源防瞎猜审计闭环 + 一键增量升级

### Added — 视觉自检闭环、跨平台防瞎猜审计、增量升级与实拍成果画廊 (`src/core/`, `tools/`, `assets/showcase/`, `README.md`)
- **跨平台零 COM 3D 渲染多视角/剖切预览与 `.glb`/`.3mf` 交付（`src/core/occ_step_preview.py`, MCP 工具 `occ_render_step_preview`）**：
  - 全纯 NumPy 像素级 Z-Buffer + 法向/实体 ID 缓冲工作室软光栅器（零 GPU / 零 OpenGL / 零 SolidWorks COM，Windows/macOS/Linux 通用）：免疫 Gmsh 局部参数面法向翻转、像素级遮挡轮廓与折边描线（零背面透视穿模）、3 点金属光照 + 屏幕空间缝隙暗化；
  - 支持真 3D B-rep 实心剖切（`section_plane='x'|'y'|'z'`），单件与多件装配体均逐体无损剖切并按 GB/T 4457.5 自动交替 45°/135° 剖面线与分色高亮；
  - 零新增第三方依赖直接导出标准二进制 glTF 2.0（`.glb`，根节点自动 `mm → m` 物理缩放）与 3D 打印切片包（`.3mf`，毫米单位有效 OPC XML）。
- **纯开源跨平台「防瞎猜读图审计 → 建模 → 独立 B-rep 与射线实测 → 3D 预览」闭环（`src/core/occ_audit_reconstruct.py`, `src/core/drawing_requirements.py`, MCP 工具 `occ_build_and_audit_reconstruction`）**：
  - 将原先仅在 SolidWorks 链路运行的 `drawing_audit.preflight`（有理数方程闭合 + 视图核查 + 缺失/矛盾阻断）与 `drawing_requirements.evaluate_spec` + `drawing_audit.verify` 完整打通至纯开源 OpenCASCADE 链路（含 `@workspace/` 来源哈希校验与精确 3D B-rep `occ.addLine` + `occ.intersect` 射线材料区间实测）；
  - `--profile full` 工具升级至 **32 个**（24 个跨平台零 COM + 8 个受守卫 SolidWorks 原生工具）。
- **一键增量升级与版本查询（`install.ps1`, `install.sh`, `tools/install_agent_plugin.py`）**：
  - 新增 `--upgrade` / `-Upgrade` / `AIMR_UPGRADE=1`，升级插件并同步技能与配置时自动保留原有 `AIMR_USER_WORKSPACE` 授权工作区路径；新增 `--version` 与体检 `plugin_version` 字段。
- **GitHub 首页 3D 实拍成果画廊（`assets/showcase/`, `README.md`）**：
  - 嵌入由内置零 COM 渲染器直接从已验收 `.STEP` 生成的 24 实例止回阀全套装配体剖视图、14 筋离心泵吸入盖剖视图与斜口铸铝阀体流道剖视图。
- **零 COM 全正反回归测试（`tests/test_workbench_v150_preview_and_audit.py`, `.github/workflows/plugin-ci.yml`）**：
  - 覆盖单件/多体 3D 剖切渲染 + `.glb`/`.3mf` 二进制/XML 格式验包、防瞎猜闭环 PASS / 欠约束阻断 / 射线与几何失配拦截、以及 `--upgrade` 工作区保留与版本校验，接入 Ubuntu + Windows 双平台 CI。

---

## [Plugin 1.4.1] - 2026-12-27 — 跨平台一键自动安装、多孔审计补强、C3D10 六策略网格兜底与真机盲测避坑沉淀

### Added — 跨平台一键自动安装与 AI 客户端接入 (`install.ps1`, `install.sh`, `tools/install_agent_plugin.py`, `README.md`)
- **跨平台一行自动安装脚本（`install.ps1` / `install.sh` + `.gitattributes` 锁定 `*.sh` LF 行尾）**：
  - 自动克隆或拉取 GitHub 源码至 `~/.aimr-cad`、创建隔离 `.venv`、安装 `requirements-plugin.txt`、注册指定客户端（`antigravity` / `codex` / `claude` / `cursor`）并自动完成环境体检与零 COM MCP stdio 冒烟自检；
  - `README.md` 与 `plugin/README.md` 置顶「一句话发给 AI 自动装」与一行终端安装指令。
- **Codex `config.toml` 安全备份与幂等自动合并（`tools/install_agent_plugin.py`）**：
  - 新增 `--write-codex-config`，自动创建 `.bak` 备份、严格校验现有 TOML 语法（损坏配置拒绝静默覆盖）并幂等更新 `[mcp_servers."aimr-cad-plugin"]` 区块。

### Fixed & Improved — 两场 SolidWorks 真机高难图纸盲测（`VALVE BODY` + 6 视图离心泵 `SUCTION END HOUSING`）沉淀
- **多点基准面打孔展开子特征严格验收（`src/core/drawing_audit.py`, `tests/test_drawing_audit.py`）**：
  - `drawing_audit.verify` 识别基准面上多坐标 `op="hole"` 特征在 SolidWorks 特征树中展开生成的 `{fid}_1 .. {fid}_N` 子节点，仅当**全部 `N` 个子特征均在只读重开特征树中存在**时才通过验证（缺失任一子特征仍严格报 `MISSING_NATIVE_FEATURE`）。
- **3D C3D10 有限元六策略自适应四面体网格兜底与相切碎面诊断（`src/core/workbench_fea_engine.py`, `tests/test_workbench_v140_composition_and_cots.py`）**：
  - `mesh_geometry_in_memory` 升级至 6 种递进网格划分策略（Delaunay / HXT / MeshAdapt 2D + 一阶划分后 `setOrder(2)` 升阶 / Frontal 3D 及 `curv=0` 各向同性兜底）；当 B-rep 存在零厚度相切棱/微小碎面触发 Gmsh `PLC Error` 时，输出清晰可执行的中文诊断建议（提示加强筋向母体埋入 `0.5–1.0 mm` 或调整 `h_max_mm`）。
- **技能避坑库扩充第 9–11 条（`plugin/skills/cad-drawing-reconstruction/references/pitfalls_r1_r12.md`）**：
  - 沉淀装饰螺纹 `cosmetic_thread_group` 独立实测闭环、360° 回转缝线避让（射线偏移 `1.5–2.0 mm`）与多点孔子特征核验、圆弧收尾零碎面放射筋与中分面 `Z=0` 齐平直纹放样等实战经验。

---

## [Plugin 1.4.0] - 2026-12-27 — 跨工具组合全链路打通 + 5 项高频教材标准件/渐开线直齿轮 + 螺旋副/最小间隙测量 + 3D C3D10 表面/内腔液压载荷

### Fixed & Improved — 跨工具无缝组合与工程工作区统一 (`src/core/`, `src/drawing/`, `tools/`)
- **全工具统一授权工作区沙箱（`src/core/app_paths.py`, `src/core/mcp_cad_engine.py`, `tools/mcp_server.py`）**：
  - `AIMR_USER_WORKSPACE` / `--workspace-dir` 现统一覆盖全部 30 个 MCP 工具（消除原 `--profile open` 22 个纯开源工具仅能读写仓库 `output/` 的割裂），并严格拦截路径穿越（`..`）、`.env`/密钥文件与仓库核心代码目录（`src/`、`.git/`、`deliverables/`、`tests/`）。
- **自定义目录装配体 → A3 装配图零解包自动衔接（`src/drawing/production_drawing.py`, `src/core/mcp_cad_engine.py`）**：
  - `render_gb_drawing(mode="assembly")` 新增 `assembly_report_path` 参数，并在仅传入 `assembly_id` + `step_path` 时自动发现自定义 `out_dir` / 授权工作区内的 `assembly_report.json`（深度递归检索 + 同目录优先），彻底打通 `occ_assemble_and_check_clash` → `render_gb_drawing`。

### Added — 机械工程高频建模、装配运动、标准件与压力有限元能力
- **真实单件螺旋副（`helical`）与 3D B-rep 精确最小间隙测量（`src/core/occ_assembly.py`）**：
  - `occ_assemble_and_check_clash` 新增 `type="helical"` 运动副（同步按 `pitch_mm` 联动平动与旋转，支持主副与 `coupled_drives`、`mm`/`deg` 双驱动单位）；
  - 通过 OpenCASCADE 原生 `occ.getDistance(3, ta, 3, tb)` 实测非干涉零件对的精确 3D B-rep 最小间隙，输出 `clearance_summary`（`min_clearance_mm`、`min_positive_clearance_mm`、`closest_positive_pair`、`touching_pairs_count`）。
- **OpenCASCADE 内核三项补强（`src/core/occ_builder.py`, `src/core/schema.py`）**：
  - 独立 `360°` 圆形截面回转环体（如 O 形圈、光圈）自动采用 4 段 90° 圆弧截面旋转（`analytic_circle=False`），彻底根治双周期环形面触发 Gmsh `Impossible to mesh periodic surface`（同时保留带辐条手轮的 `analytic_circle=True`）；
  - 实现真非对称倒角（支持 `distance2` 双距离或 `angle != 45°` 真实三角切角，经 `10×10×10` 方块 `1×3` 倒角实测精确体积 `944.000 mm³`）；
  - 扩展 `pattern`（线性/圆周阵列）支持 `loft`（含 `mode="cut"`）、`sweep` 与 `cut_sweep` 源特征（放样圆周阵列体积实测零误差）。
- **5 项高频教材标准件与传动件（`src/core/cots_transmission_parts.py`, `src/core/cots_standard_parts.py`, `src/core/mcp_cad_engine.py`）**：
  - `generate_cots_standard_part` 标准件库由 7 类扩展至 **12 类**：新增 `spur_gear`（GB/T 1357 精确渐开线直齿轮，可选 GB/T 1096 键槽）、`double_end_stud`（GB/T 898 双头螺柱）、`dowel_pin`（GB/T 119.1 圆柱销）、`bore_circlip`（GB/T 893.1 孔用弹性挡圈 + 槽参数）与 `o_ring`（GB/T 3452.1 O 形密封圈 + 静/动密封沟槽参数），全部支持一键编译单实体零告警 `.STEP`。
- **3D C3D10 有限元一致二次面单元法向表面压力与内腔液压载荷（`src/core/workbench_fea_engine.py`, `src/core/mcp_cad_engine.py`）**：
  - `run_fea_c3d10` 新增 `pressure_mpa` 与 `pressure_region`（`face` 外表面、`internal_cavities` 7 射线半球包围自动识别压力容器/阀腔/通孔、`radial_bore` 指定圆柱内孔壁），采用 6 点 4 阶 Dunavant 曲面积分严格作用于 C3D10 外向二次 T6 边界面；
  - 拉梅厚壁圆筒（`Ri=15, Ro=25, H=50, p=10 MPa`）自动识别内腔湿面积误差仅 `0.003%`、力学平衡误差 `2.23e-14`，实体无腔体反例严格拦截报错。
- **跨平台零 COM 永久正/负向回归测试（`tests/test_workbench_v140_composition_and_cots.py`, `.github/workflows/plugin-ci.yml`）**：
  - 新增 5 大端到端正/负向回归用例并接入 GitHub Actions Ubuntu + Windows 双平台 CI。

---

## [Plugin 1.3.2] - 2026-12-27 — 裁剪圆环面精确包络、铸造外凹筋圆弧壁厚防误报、C3D10 FEA 曲率兜底与多实体含螺纹装配无损剖切

### Fixed — 由 11 项 BOM / 24 实例 `FEED CHECK VALVE` 全套装配盲测暴露的 4 项内核根因 (`src/core/`, `src/drawing/`)
- **裁剪圆环面（`Torus`）精确参数 UV 极值包围盒（`src/core/occ_wall_geometry.py`, `src/drawing/production_drawing.py`, `src/core/occ_assembly.py`）**：
  - 新增 `_tight_torus_face_bbox`，对 `Torus` 裁剪面执行 `25×13` UV 采样 + `9×9` 局部极值精化 + 边界曲线采样，彻底消除 OpenCASCADE `BRepBndLib` 对回转凹圆角（如 `R12` 法兰过渡角）和手轮圆环面产生的 `+1.47 ~ +6.8 mm` 分析包围盒虚涨；
  - 同步接入 `production_drawing.py`（A3 零件图/装配图）与 `occ_assembly.py`（装配组件包络），使 `1. Body` 实测与出图尺寸由虚涨 `265.472 × 208.945 × 251 mm` 恢复精确 **`264.0 × 206.0 × 251.0 mm`**、`3. Hand Wheel` 恢复精确 **`166.0 × 166.0 × 26.0 mm`**（全链路纯 Python `float`）。
- **铸造外凹加强筋圆弧不再误判为孔边距穿壁（`src/core/occ_wall_geometry.py`）**：
  - 在 `exterior_breakouts` 中校验曲面凸台轴向，豁免同时满足「圆心严格位于坯料外部（`outside=True`）+ 浅包角（`sweep ≤ 105°`）+ 仅与正交轴向凸台相交（如 `Y` 向 `R30` 顶筋圆弧接 `Z` 向法兰）」的外凹铸造筋圆弧，使 `1. Body` 实测最小孔边距恢复真实 **`10.5 mm`**；平行轴破壁孔负向对照仍 100% 拦截 `THIN_EDGE_WALL`。
- **复杂多孔圆角铸件 C3D10 FEA 自动网格曲率 `0` 兜底（`src/core/workbench_fea_engine.py`, `src/core/mcp_cad_engine.py`）**：
  - 当 Gmsh 在粗 `h_max` + 曲率加密（`curvature_pts > 0`）下返回空节点/空单元或超出 `max_dofs` 时，自动按 `(12, 10, 8, 0)` 阶梯降级至 `MeshSizeFromCurvature=0` 各向同性 Delaunay 兜底，`1. Body` 无需手调 `h_max_mm` 即可在 `35,781 DOFs` 一次自动收敛（`SF=17.87`, `f1=500.35 Hz`）。
- **多实体含螺纹重叠装配体 `occ_slice_section` 逐体无损剖切（`src/core/occ_section_slice.py`）**：
  - 当 `len(vols) > 1` 时改为对每个实体分别复制切面执行独立 `occ.intersect` 再合并 2D 截线区间，根治单次复合布尔在含螺纹旋合重叠（如 `7. Spindle` 与 `2. Cover` / `M10` 螺母）时静默丢弃阀杆实体的缺陷；24 实例 `FEED CHECK VALVE` 在精确 `Y = 0.0` 全剖面一次 `PASS`（0 缺陷，剖面面积 `46,526.90 mm²`）。
- **零 COM 正反回归扩充与 24 实例 `FEED CHECK VALVE` 全链路验证（`tests/`）**：
  - 新增 4 项正/负向永久回归：`test_trimmed_torus_bbox_is_exact_without_occt_bloat`、`test_exterior_concave_gusset_rib_passes_while_parallel_boss_breakout_fails`、`test_multibody_assembly_with_thread_overlap_preserves_spindle_on_symmetry_plane` 与 `test_mcp_run_fea_c3d10_curvature_zero_fallback_recovers_from_empty_curvature_mesh`；
  - 完整复验 11 项 BOM / 24 实例 `FEED CHECK VALVE` 全套装配（23/23 配合误差 `≤ 3.1e-7 mm`、0 结构干涉、18/18 螺纹副自动识别、阀杆+阀芯联动升程与手轮 `360°` 扫掠全程无碰撞、反向超程对照组检出 2 处真实碰撞）。

---

## [Plugin 1.3.1] - 2026-12-27 — 剖分式轴承箱盖 B-rep 壁厚计量与倒圆精准包络强化补丁

### Fixed — 复杂剖分铸件与环面倒圆 B-rep 独立计量 4 项修复 (`src/core/`)
- **剖分式半圆轴承座（`180°` 开口孔）与内拱正交落面识别（`src/core/occ_wall_geometry.py`, `src/core/occ_step_measurement.py`）**：
  - 新增 `split_half_bore_info` 拓扑判定，严格要求 `180°` 半圆弧 + 轴心位于外平面 + 直径双侧正交落于外剖分平面（`|n_cyl·n_plane| ≤ 0.02`），仅排除开口底面那一侧并继续严格校验其余三向及外包耳座拱壁厚（薄壁拱反例 `0.5 mm` 与侧面擦边穿壁孔依然 100% 拦截 `THIN_EDGE_WALL`）；
  - 在 `exterior_breakouts` 中同步识别正交落于外剖分平面的内拱腔壁，不再将剖分箱盖底面内拱开口误判为穿壁。
- **外露加强筋侧面不再误报薄壁盲腔（`src/core/occ_step_measurement.py`）**：
  - 通过外周直边邻接平面向实体侧延伸（`≥ 0.05 mm`）的拓扑探测，精准区分外露凸起筋/凸台侧面与真正四面围墙的封闭盲腔，同步消除 A3 续表伪盲腔标注；真封闭 `0.4 mm` 薄壁盲腔反例依然严格触发 `THIN_POCKET_WALL`。
- **正交曲拱上的 `90°` 内凹圆角端帽交线防误报（`src/core/occ_wall_geometry.py`）**：
  - 过滤垂直 `R3` 筋圆角坐落正交曲拱面产生的微小端帽交线（`sweep ≤ 105°` 且轴向跨度 `< 15%`），杜绝圆角后误报穿壁。
- **根治 OpenCASCADE 环面倒圆后 3D 实体包围盒虚胀（`src/core/occ_step_measurement.py`）**：
  - `measure_step_geometry` 改为取全部 2D 边界面包围盒精确并集（替代受 `BRepBndLib::Add(TopoDS_Solid)` 缝合公差虚胀的 3D 实体包围盒），消除复杂倒圆件 `±0.0366 mm` 虚胀导致的伪 `DIMS_MISMATCH` 与基准面偏移。
- **零 COM 正反回归与 46 特征复杂剖分箱盖实战验证（`tests/test_workbench_casting_regression.py`）**：
  - 新增 `test_split_housing_half_bore_passes_and_breakout_controls_fail` 与 `test_protruding_rib_face_not_pocket_while_thin_blind_pocket_fails`（铸件回归扩至 10 项）；
  - 全链路验证 46 特征含 8 处 `R3` 铸造圆角、双不等拱罩与 `9.6°` 倾斜检查窗的 `BOX COVER`：`bodies=1`, `warnings=[]`, `230.0×104.0×70.833 mm` 零误差、`occ_measure_and_accept_step = PASS`（实测最小孔边距精确 `2.5 mm`）、4 剖面 `PASS (0 findings)`、CNC DFM `99/100`、2 页零重叠 A3 工程图 `100%` 覆盖、`49,581` DOF C3D10 FEA 通过。

---

## [Plugin 1.3.0] - 2026-12-27 — 复杂铸件多页 A3 出图与 B-rep 拓扑壁厚验收、离心泵蜗壳减材曲面放样（S14）、C3D10 FEA + 3D SIMP 轻量化闭环（S15）、13 本实战手册体系

### Added — 2 本高难工程专题实战手册 (`plugin/skills/**/references/`，累计 15 领域 / 13 本手册)
- **离心泵蜗壳与变截面螺旋流道手册（`cad-drawing-reconstruction/references/shape_playbooks/10_volute_spiral_casings_and_curved_ribs.md`，S14）**：Stepanoff 等角扩压蜗壳内外双放样建模范式、减材放样 `loft(mode="cut")` 替代自交抽壳策略、单段连续多站放样防接缝熔合崩溃与隔舌薄壁偏移负对照验收规范。
- **3D 二阶 C3D10 FEA 静力学/模态校核 + 3D SIMP 拓扑轻量化工程闭环手册（`cad-gb-standards-and-verify/references/03_fea_c3d10_and_simp_topology_closed_loop.md`，S15）**：基准校核 → 3D SIMP 传力路径寻优（保留装配接口 `passive_boxes` 与单连通性检查）→ CNC 可加工重构（圆角减重窗 + DFM 100 分）→ 终版 FEA 强刚度/模态复核 + 过薄失稳反例四阶段闭环。

### Added & Fixed — 复杂铸件工程图与 B-rep 拓扑壁厚验收升级 (`src/core/`, `src/drawing/`)
- **多页 A3 续表出图与对称特征分组（`src/drawing/production_drawing.py`, `src/drawing/part_dim_extractor.py`）**：
  - 针对多孔/多腔复杂铸件新增自动分页 A3 工程图续表与 4×/对称特征归并标注，在盲测铸铁泵体上将尺寸覆盖率由 `64.1%` 提升至 `100.0%`、截断特征由 `29` 降至 `0`、重叠数保持 `0`；
  - 修复通腔壁面作为内凹底面边界（`recess_wall=True` 且 `depth_mm=None`）时触发 `TypeError` 的边界缺陷，并新增永久回归 `test_through_recess_wall_does_not_crash_drawing`。
- **复杂铸件 B-rep 拓扑壁厚与跨轴孔组/中文约束验收（`src/core/occ_wall_geometry.py`, `src/core/occ_step_measurement.py`, `src/core/occ_acceptance.py`, `src/core/occ_req_parser.py`）**：
  - 独立抽离 `occ_wall_geometry.py` 实测内凹贯通通道（`opens_into_recess`）、齐平锪平（`flush_spotface`）、曲面外壁突破（`exterior_breakouts`）与平面倒角判定；
  - 扩展 `requirements` 支持 `bbox_mm`、跨轴/进刀侧多组 `hole_groups` 与中文 `总长/总宽/总高` 自然语言 `constraint_ir` 精确解析。

### Added & Fixed — OpenCASCADE 减材放样、防 Runge 爆裂与 C3D10 FEA / SIMP 求解器加固 (`src/core/`, `src/ai/`)
- **原生减材 3D 放样与曲面放样防振荡修复（`src/core/occ_builder.py`, `src/core/schema.py`, `src/core/feature_layering.py`, `src/ai/instruction_schema.py`）**：
  - 支持 `op: "loft", mode: "cut"` 并自动归入 `LAYER_CUT` 分层，截面数量上限由 `32` 放宽至 `64`；
  - 修复 OpenCASCADE 对 `>= 3` 站非直纹曲面放样默认全局 $C^2$ 产生 Runge 外鼓爆裂的问题，改用 `continuity="C1", parametrization="ChordLength", maxDegree=3`，经 Stepanoff 离心泵蜗壳验证外包络精确 `204.27 × 224.0 × 115.0 mm`、壁厚均匀 `6.25–6.75 mm`、三剖面零缺陷，偏移砂芯反例精准仅检出隔舌区失败。
- **3D C3D10 FEA 与 3D SIMP 求解器工程诊断加固（`src/core/workbench_fea_engine.py`, `src/core/occ_topology_opt.py`, `src/core/mcp_cad_engine.py`）**：
  - `workbench_fea_engine.py` 新增自由度平衡残差（`free_dof_residual`）、特征对残差（`eigen_residual`）与非正特征值守卫；新增复杂多口铸件 Delaunay 3D 网格失败自动回退 **HXT（`Algorithm3D=10`）** 与可调 `curvature_pts` 参数；
  - `mcp_cad_engine.py` 将 `run_fea_c3d10` DOF 内存保护硬顶与内核对齐至 `60,000` 并采用渐进曲率表 `(12, 10, 8)` 防止粗化退化；
  - `occ_topology_opt.py` 新增单连通分支审计、OC 更新后终态柔度复核、被动/载荷区保形校验与可选体素场导出（`include_voxel_fields`）。
- **零 COM 跨平台 CI 永久回归与未见复杂阀体端到端实战盲测**：
  - 新增 3 套 100% 独立零 COM 回归测试并纳入 `.github/workflows/plugin-ci.yml`：`tests/test_workbench_casting_regression.py`（8 项）、`tests/test_workbench_s14_volute_casing.py`（4 项）、`tests/test_workbench_s15_fea_simp_closed_loop.py`（4 项）；
  - 全链路无捷径通过全新未见 4 法兰 S 形隔板铸铝阀体（`VALVE BODY`, `105×78×97 mm`）7 工具真实 stdio MCP 盲测：`occ_build_part` 单实体零告警、`occ_measure_and_accept_step` `PASS`（中文约束 100% 覆盖）、`occ_slice_section` 3 剖面 `PASS (0 findings)`、`dfm_audit_part` 诚实检出键槽 90° 内尖角、`render_gb_drawing` 2 页零重叠 `100%` 覆盖且红线 #6 阻断未确认 `CAST ALUMINIUM` 投产、`run_fea_c3d10` 53,334 DOF 探索性静力学+3 阶模态求解通过。

---

## [Plugin 1.2.0] - 2026-12-26 — 偏心双滑块 360° 动态防撞、解析拔模注塑与 3D 射线倒扣审计、11 本实战手册体系

### Added — 2 本高难工程专题实战手册 (`plugin/skills/**/references/`，累计 13 领域 / 11 本手册)
- **偏心滑块机构与 360° 动态防撞手册（`cad-editable-assembly/references/02_eccentric_slider_mechanisms_and_dynamic_clash.md`，S12）**：三元子泵 / 奥尔德姆联轴器 / 苏格兰轭闭式卡丹圆运动学方程、ISO 实配中差间隙表（`H7/f7`、`H9/f9`、`H7/h7`）、多紧固件螺纹旋合声明与正反偏心防撞双检规范。
- **拔模注塑/压铸件、均厚抽壳与分型面倒扣审计手册（`cad-gb-standards-and-verify/references/02_drafted_injection_molding_and_parting_audit.md`，S13）**：`draft_angle` 正负号规范、“先倒外角再抽壳”均厚壁策略、顶壁埋入防贴面裂体、`0.6t` 减胶筋柱防缩痕比例、分型面下向止口设计与 A/B 模半区倒扣验收流程。

### Added & Fixed — OpenCASCADE 装配运动、解析拔模与注塑 DFM 内核升级 (`src/core/`, `src/validation/`)
- **原生偏心滑块耦合运动副（`src/core/occ_assembly.py`）**：
  - 在 `motion_joints[].coupled_drives` 中新增 `"type": "eccentric_slider"`，提取共享 `_rodrigues_rotate` 与 `_apply_drive_transform`（同步支持运动防撞扫掠与 3D 红色干涉高亮体提取），自动校验 `slot_dir ⊥ axis`；
  - 经 13 件 / 20 实例三元子泵完整装配验证（9 处螺纹旋合精准归类、9/9 工位 360° 全清零碰撞；反例改偏心距 `e=7.0 mm` 检出 `INTERFERENCE_DETECTED` 并输出 3D 红体高亮）。
- **OpenCASCADE 解析拔模与壳前圆角屏障（`src/core/occ_builder.py`, `src/core/feature_layering.py`）**：
  - 补齐 `extrude`、`cut`、`pattern` 与 `rib` 的真实 3D `draft_angle` 几何构建：`circle` 使用精确解析圆锥 `occ.addCone`，`rect`/`polygon` 构建纯解析平面多面体（`N+2` 个真 `Plane` 面，彻底避免 B-spline 导致后续 `addThickSolid` 壳体翻转），`path` 支持相切线弧等距放样，`rib` 构建解析平面锥形筋体；
  - 增强 `fillet`/`chamfer` 的 `vertical_corners` 选边以支持带拔模倾角的斜棱，并在 `feature_layering.py` 将 `shell` 前置圆角/倒角纳入屏障，保证“先倒外圆角再抽壳”自动保持转角均厚壁。
- **2-Plate 注塑/压铸 3D 射线死锁倒扣检测（`src/validation/dfm_audit.py`）**：
  - 在 `audit_step_brep_dfm(..., process="casting_molding")` 中升级带符号 A/B 模半区拔模分析（`a_side_draft_face_count` / `b_side_draft_face_count` / `min_side_draft_deg`），并新增矢量化 Möller–Trumbore 3D 表面三角面片射线遮挡审计，精准拦截反拔模凹槽、侧向悬挑与微米级内腔倒扣台阶（`DFM-BREP-UNDERCUT`, `FAIL`）。
- **零 COM 全量回归扩充与真实未见图端到端盲测验证**：
  - 在 `tests/test_workbench_occ_section_slice.py` 新增 `test_13_s12_eccentric_slider_kinematics_and_dynamic_clash` 与 `test_14_s13_draft_angle_extrude_rib_shell_and_dielock_undercut_audit`（共 14 项形态/内核回归）；
  - 全链路无捷径完成全新未见铸铁泵体工程图盲测（`cad_crop_drawing_region` → `occ_validate_and_autofix` → `occ_build_part` 44 特征单实体零告警 → `occ_slice_section` 3 剖面 `PASS` → `dfm_audit_part` `99/100` → `render_gb_drawing` 一键输出零重叠 GB/T 14689 A3 矢量 PDF + 8 图层 DXF，诚实阻断未确认材料牌号直接投产）。

---

## [Plugin 1.1.0] - 2026-12-26 — 11 类高阶机械形态专题突破、OpenCASCADE 内核深度加固与 9 本实战手册体系

### Added — 9 本渐进式机械形态与工程专题实战手册 (`plugin/skills/**/references/`)
- **零件重建专题手册（`cad-drawing-reconstruction/references/`）**：
  - `rib_and_section_reading.md`：铸件加强筋、纵剖不画剖面线规则、`section_scopes` / `junction_continuity` 拓扑门禁与 `occ_slice_section` 双剖面防背空验收；
  - `shape_playbooks/03_dual_sided_lids_and_tangent_contours.md`（S3）：双面铸件盖板、多圆弧相切轮廓、内腔分隔筋与外缘定向倒圆；
  - `shape_playbooks/04_multithickness_shell_and_ribs.md`（S4）：变壁厚抽壳、中空拱顶、斜交孔与内置加强筋；
  - `shape_playbooks/05_swept_elbows_and_passages.md`（S5）：弯头、多口歧管与带符号偏移扫掠内流道；
  - `shape_playbooks/06_variable_lofts_and_spatial_curves.md`（S6）：3D 空间非平行截面变径放样、平行传输防扭曲与 G1 球头过渡；
  - `shape_playbooks/07_oblique_passages_and_valve_bodies.md`（S7）：斜轴阀体、斜臂与腰形流道扫掠切除；
  - `shape_playbooks/08_helical_springs_threads_and_turned_shafts.md`（S10）：磨平压缩弹簧、M16×2 3D 实体螺纹与 GB/T 6403.5—2008 图 1e 砂轮越程槽阶梯轴；
  - `shape_playbooks/09_multi_face_cast_enclosures_and_datum_frames.md`（S11）：六面铸铝变速箱体、`extrude` 与 `from_plane` 切削局部坐标系对照、正交轴承孔与显式 DIN/ISO 非国标倒角。
- **装配与钣金专题手册**：
  - `cad-editable-assembly/references/01_single_sheet_multipart_and_coupled_motion.md`（S8）：单页多件装配图拆解、DIN 7984 矮头内六角螺钉、横钻油孔同轴鲁棒性与齿轮副耦合运动干涉扫掠；
  - `cad-gb-standards-and-verify/references/01_sheet_metal_multibend_and_flat_dxf.md`（S9）：正反交替（`UP/DOWN`）与斜角（`60°/90°`）多折弯钣金、折弯斜腿冲孔、`2.5t+R` 孔边距 DFM 门禁与 1:1 四图层激光切割展开 DXF。

### Added & Fixed — OpenCASCADE 几何内核、装配与工艺规则系统级升级 (`src/core/`)
- **任意平面 B-rep 剖面切片与连续性验收工具（`occ_slice_section`，MCP `full` 扩至 30 工具）**：支持单实体与多实体贴合装配体逐面扫描线区间并集剖切（彻底消除共面贴合偶奇反转），自动拦截 `RIB_BACK_VOID`、`UNINTENDED_THROUGH_GAP`、`CAVITY_INTRUSION` 并输出矢量剖面 PNG 与 JSON。
- **草图与扫掠/放样内核加固（`schema.py`, `occ_builder.py`）**：
  - `path` 支持拐角 `fillet_r` 与切线闭合；`fillet`/`chamfer` 支持 3D `bbox` 空间精准选边、`outer_top_edges` 目标及 `allow_nonstandard: true` 显式放行图纸实标 DIN/ISO 尺寸（如 `C1.5`），同时默认严格保留 GB/T 6403.4 门禁；
  - `sweep`/`cut_sweep` 支持带符号 `start_offset` 与多标架（`trihedron`）自动回退；`loft` 原生支持 3D 非平行空间截面平行传输防扭曲放样与 `maxDegree=3`；解析面（plane/cylinder/cone/sphere/torus）与 B 样条面分离计算精确包围盒。
- **多折弯钣金与 1:1 四图层 DXF（`manufacturing_primitives.py`, `occ_builder.py`）**：升级 `_build_bent_sheet_metal_solid` 为逐折角独立 `UP/DOWN` 符号的解析圆柱圆弧折弯（零蝴蝶结自交），新增 `leg_cutouts`（`circle`/`slot`/`rect` 含 `fillet_r`）局部法向防贯通冲孔、`compute_bent_polyline_flat_blank` 中性层展开与 `HOLE_TOO_CLOSE_TO_BEND`（`< 2.5t + R`）/`CUTOUT_TOO_CLOSE_TO_EDGE`（`< 1.5t`）DFM 审校，升级 `write_sheet_metal_flat_dxf` 导出 `OUTER_CONTOUR`、`INNER_CUTOUTS`、`BEND_LINES`（绿 UP / 蓝 DOWN）、`BEND_NOTES` 四图层 1:1 激光下料 DXF。
- **螺旋弹簧、3D 实体螺纹与 GB/T 6403.5 真实圆弧越程槽（`occ_builder.py`, `compiler.py`, `manufacturing_primitives.py`）**：
  - 修复原 `helix` 使用 `addBSpline` 控制点内缩及首弦切线导致牙底逐圈漂移的缺陷，升级为固定径向四弧锁缝 `addThruSections` 放样（及长圈 `addSpline` 插值 + 解析起切线）；
  - 针对含 `helix(mode="cut")` 的圆柱毛坯改用原生单缝 `occ.addCylinder` 偏相 `+0.42 rad`，根治四象限圆弧接缝引发的布尔空切；
  - 新增 L1 `HELIX_TAPER_AXIS_CROSSING` 负锥越轴守卫；`skf_shaft_shoulder_spec` 与 `shaft_undercut` 升级为 GB/T 6403.5 图 1a/1e 真实解析圆弧 + 45° 过渡并支持显式 `b1/b2/h/r` 覆盖。
- **装配体与标准件升级（`occ_assembly.py`, `cots_standard_parts.py`）**：新增 DIN 7984 矮头内六角圆柱头螺钉（M4–M20）；新增 `mate_to.source_center_mm`、15° 同轴过滤防横钻油孔劫持与 `motion_joints[].coupled_drives` 齿轮/同步机构耦合防撞扫掠。
- **零 COM 全量回归护栏**：新增 `tests/test_workbench_occ_section_slice.py`（12 项涵盖 S1–S11 正反例）与 `tests/test_shape_study_s10_helix_shaft.py`（独立 STEP 往返剖面实测）。

---

## [Plugin 1.0.0 / 4.9.0] - 2026-12-24 — 面向任意 AI Agent 的跨端机械工程 CAD 插件正式版（GitHub 发布就绪）

### Added — 跨端 Agent 插件包与经验沉淀层 (`plugin/` + `.claude-plugin/`)
- **标准跨端插件清单元数据**：新增 Antigravity 插件清单（`plugin/plugin.json`、`plugin/mcp_config.json`、`plugin/assets/logo.png`）、Claude Code 插件与市场清单（`.claude-plugin/plugin.json`、`.claude-plugin/marketplace.json`）、跨平台依赖清单（`requirements-plugin.txt`，Linux/macOS 自动跳过 `pywin32`）以及双语插件主页（`plugin/README.md`）。
- **工程红线与 3 套渐进式技能（Skills）**：将 R1–R12 及实机建模经验系统提炼为常驻红线规则（`plugin/rules/AGENTS.md`）与 3 套技能（`cad-drawing-reconstruction` 含 v3 契约速查与踩坑库、`cad-editable-assembly`、`cad-gb-standards-and-verify`）。
- **零第三方依赖跨端一键安装器与环境体检**（`tools/install_agent_plugin.py`）：支持 `--check` 体检与 `--target antigravity|codex|claude|cursor|print`、`--profile full|open|solidworks`、`--workspace-dir`、`--dry-run` 安全接入。
- **跨平台插件 CI 与脱敏护栏**（`.github/workflows/plugin-ci.yml`、`tests/test_agent_plugin_packaging.py`）：在 `ubuntu-latest` 与 `windows-latest` 自动验证插件元数据、4 端安装器、三档 MCP 工具清单、stdio 冒烟与零个人路径/密钥泄漏。

### Added — 统一双核 MCP 服务与 SolidWorks 守卫工作流升级 (`tools/mcp_server.py`, `src/core/solidworks_agent_mcp.py`, `src/core/reconstruction.py`)
- **统一三档 MCP Profile**：保留默认 `open`（21 个零 COM 纯开源工具）与 `--solidworks-agent`（等价 `--profile solidworks`，8 工具），新增 `--profile full`（`aimr-cad-plugin v1.0.0`），聚合 **29 工具 · 9 MCP 资源 · 5 Prompt** 并做启动期唯一性冲突校验。
- **3 个高价值 Agent 易用性新工具 + 长任务防超时**：
  - `cad_crop_drawing_region`：纯离线 PNG/JPG/BMP/TIFF/PDF 网格与框选高清放大裁切（防大图漏读，附原图 SHA-256 与像素炸弹保护）；
  - `solidworks_init_reconstruction_draft`：一键生成原图 SHA 绑定的 v3 四件套脚手架（未闭合项自动挂 `unconfirmed/manual` 诚实阻断防瞎猜）；
  - `solidworks_assemble_editable`：将工作台已修复的「仅固定基座 + 静态件保留可编辑同轴/贴合配合 + 只读重开复核配合树与零干涉」能力正式接入 MCP；
  - `solidworks_build_reconstruction` 新增 `async_mode=true` 后台异步防超时与 `agent_job.json` 轮询；支持 `--workspace-dir` / `AIMR_USER_WORKSPACE` 外部用户工程目录与 `@workspace/` 隔离边界。

### Fixed — 原生装配可编辑性与子特征螺纹验收
- 修复 `src/core/workbench_assembly.py` / `src/assembly/declarative_runner.py` 静态件被自动设成固定并丢弃配合的缺陷，只固定基座并保留可编辑原生配合与重开核验。
- 修复 `src/core/drawing_audit.py` 仅扫描顶层特征树导致回转体子特征装饰螺纹误报缺失的问题，并补齐回归单测。

---

## [4.8.0] - 2026-12-19 — 五大代差突破合集完整封板：闭环机构 3D 几何约束求解器与耦合仿真、3D SIMP 轻量拓扑优化与 `run_web.py` 模块化架构拆分

### Added — 突破 4 · 闭环机构三维几何约束求解器（3D GCS）与多自由度耦合运动仿真
- **无万向节死锁 6-DOF `SE(3)` 闭环几何约束求解器**（`src/core/occ_kinematics_gcs.py`）：基于 Rodrigues 旋转向量 + `scipy.optimize.least_squares` 与分支连续同伦延拓，原生支持 7 类 3D 约束（`fixed`/`revolute`/`prismatic`/`spherical`/`point_distance`/`plane_coincident`/`gear_ratio` 连续角展开）与不可达死点诚实诊断（`KINEMATIC_UNREACHABLE`）；37 站曲柄滑块与解析解偏差 `0.000046 mm`，Grashof 四杆全周期收敛，`-16/24` 齿轮副 360° 精准转角 `120.000°`。
- **全周期 OpenCASCADE 3D 布尔碰撞扫掠与 WebGL 6-DOF 动画播放器**（`src/core/occ_mechanism_sim.py`、`web/workbench/viewer-3d.js`、`web/workbench/index.html`）：通过 `occ.affineTransform` + `occ.intersect` 对闭环轨迹多刚体逐站扫掠并提取 3D 红体/红框 `clash_overlays`，内置 `slider_crank`、`four_bar` 与真实 16×24 齿直齿轮副 `gear_train` 三类零额度预设；升级 GLSL ES 1.00 兼容 `uPartMat4` 着色器、Gram–Schmidt 正交旋转插值与 60 FPS 循环播放控件。

### Added — 突破 5 · 纯开源 3D SIMP 轻量拓扑优化引擎 + 21 工具 MCP v2
- **3D `HEX8` SIMP 轻量化寻优与 OpenCASCADE 水密 STEP 重构**（`src/core/occ_topology_opt.py`、`web/workbench/viewer-3d.js`、`web/workbench/index.html`）：基于 `numpy` + `scipy.sparse` (`spsolve`) + `gmsh` 实现 2×2×2 高斯积分精确 3D 六面体单元刚度、锥形灵敏度滤波、OC 二分精确体积约束、非设计保形接口区（`passive_boxes`）、任意外部 `.STEP` OpenCASCADE 体素化（`gmsh.model.isInside`）、6 邻域 BFS 连通性检查与零软材料作弊的 0/1 实模二值 FEA 二次复核；经 3D 最大盒体合并与 `occ.fuse` 快速导出单实体水密 `.STEP`（体积误差 `0.00e+00`），内置 `cantilever_beam`（减重 55.0%，比刚度增益 `1.19×`）、`mbb_bridge`（减重 57.81%，增益 `1.40×`）、`l_bracket`（减重 54.81%，增益 `1.34×`）零额度预设与 3D 视窗一键体验。
- **MCP v2 扩展至 21 工具**（`src/core/mcp_cad_engine.py`、`tools/mcp_smoke_client.py`）：新增 `solve_mechanism_gcs`、`build_mechanism_simulation`、`list_topology_presets` 与 `run_topology_optimization_3d`（共 **17 个零 COM 纯开源工具 + 4 个向后兼容旧工具 + 5 资源 + 3 Prompt**）。

### Changed — `run_web.py` 模块化架构拆分（`-71.3%` 瘦身，100% 兼容）
- **外置静态模板 + 4 个领域 FastAPI `APIRouter`**（`web/workbench/index.html`、`src/api/runtime_bridge.py`、`router_occ_cad.py`、`router_manufacturing.py`、`router_workspace.py`、`router_case_language.py`、`run_web.py`）：将 3,443 行内联 HTML 与 89 条核心路由按领域彻底解耦，`run_web.py` 由 **7,535 行** 降至 **2,162 行**，保留全部 159 条原有路由与单测 monkeypatch 钩子 100% 兼容，总挂载路由扩展至 **162 条**。

## [4.7.0] - 2026-12-19 — 三大代差突破合集：矢量 PDF/DXF 原生读图、工业级 CAD+CAE MCP v2 服务、全局参数方程与 3D 选面/选边直接建模

### Added — 突破 1 · 矢量 PDF / DXF 原生几何读图引擎
- **零新增依赖原生几何解析与 0-LLM 离线重建**（`src/core/vector_drawing_parser.py`、`workbench_drawings.py`、`drawing_planner.py`、`run_web.py`、`web/workbench/drawing.js`）：直读 ASCII/GBK `.DXF`（含 `BLOCKS`/`INSERT`/`bulge`/`DIMENSION` 与 8 图层 DXF R12）及 `pymupdf` 矢量 `.PDF` 几何图元，输出结构化 `aimr.vector_drawing_ir.v1`；对几何唯一确定的孔板、圆法兰、盲沉孔、盲腔与通槽件实现零云端额度离线确定性 2D→3D 重建（DXF/PDF 闭环体积与包络误差 `0.000000`），缺厚度/缺单位/跨视图矛盾严格拦截拒猜；工作台新增 `.dxf` 全入口拖放、免密钥 `POST /api/workbench/drawing-reads/{read_id}/vector-plan` 及「📐 离线矢量读图（零额度）」按钮。

### Added — 突破 2 · 工业级纯开源 CAD + CAE MCP v2 服务（零 SolidWorks COM）
- **标准化 Agent 工程基础设施**（`src/core/mcp_cad_engine.py`、`tools/mcp_server.py` v2.0.0、`tools/mcp_smoke_client.py`、`tools/package_release.py`）：基于 MCP 2024-11-05 / JSON-RPC 2.0 / `stdio` 开放 **17 个工具**（13 个零 COM 纯开源工具：`occ_validate_and_autofix`、`occ_build_part`、`occ_measure_and_accept_step`、`occ_assemble_and_check_clash`、`vector_read_drawing`、`render_gb_drawing`、`dfm_audit_part`、`import_external_step`、`generate_cots_standard_part`、`build_factory_release_pack`、`run_fea_c3d10`、`occ_inspect_step_topology`、`occ_direct_edit_step`，加 4 个 100% 向后兼容旧工具）、**5 个结构化资源**（`aimr://spec/schema-v2` 等）与 **3 个工程闭环 Prompt**；启动时通过 OS `fd=1 → fd=2` 管道隔离彻底消除 Gmsh/OpenCASCADE C++ 原生日志污染协议流，支持 `--print-config` / `--list-tools` 并纳入正式发布包白名单。

### Added — 突破 3 · 全局参数联动方程 + 3D 视窗直接选面/选边建模
- **AST 安全沙箱零件与装配级参数方程**（`src/core/parametric_equations.py`、`schema.py`、`occ_builder.py`、`occ_assembly.py`、`run_web.py`）：零 `eval` 纯 AST 白名单求解器支持拓扑排序、循环依赖路径拦截、上下限校核及零件/多件装配跨件参数传播（`POST /api/workbench/params/evaluate`），修改主尺寸自动联动配对件与 `pos_mm`/配合再生。
- **B-rep `face_id`/`edge_id` 射线拾取与任意/外部 `.STEP` 直接编辑**（`src/core/occ_direct_edit.py`、`occ_builder.py`、`web/workbench/interactive-cad.js`、`viewer-3d.js`、`run_web.py`）：网格提取直出逐面 `faces`（`F1..Fn`）与逐边 `edges_meta`（`E1..Em`）；新增 `/api/workbench/step-topology` 与 `/api/workbench/occ-direct-edit`，支持对自建件或外部导入 `.STEP` 直接 **选面打孔、拉伸凸台、挖矩形槽、选边圆角 R、倒角 C、圆柱孔扩缩径**；3D 视窗新增 Möller–Trumbore 射线选面与像素线段选边、零额外 GPU 缓冲 WebGL 高亮、`🎯 选面` / `✏️ 选边` / `↩ 撤销直接编辑` 与 `📐 全局参数联动方程` 实时面板。

## [4.6.1] - 2026-12-19 — OpenCASCADE 扫描切除与圆角/倒角实测验收标注、3D 干涉红区高亮与高清截图、核心模块职责解耦

### Added — OpenCASCADE 内核能力与 3D 视窗体验升级 (P1)
- **原生扫掠切除与螺纹标注数据流**（`src/core/occ_builder.py`）：实现 `op == "cut_sweep"`（支持直段与三点切向圆弧组合路径扫掠切除及切除前后体积差防空切守卫）；原生承接 `op == "cosmetic_thread"` 与螺纹孔元数据并统一输出 `thread_annotations`；扩充 `fillet` / `chamfer` 选边目标支持 `hole_rims` 与 `shoulder`。
- **圆角（R）与 45° 倒角（C）真实 B-rep 实测验收与工程图自动标注**（`src/core/occ_step_measurement.py`、`occ_acceptance.py`、`nl_constraint_parser.py`、`part_dim_extractor.py`、`production_drawing.py`）：底层 OpenCASCADE B-rep 直接识别局部扫角圆角圆柱/环面及 45° 平面/圆锥倒角，支持显式结构化验收与自然语言数值偏差拦截（`FILLET_MISSING`、`FILLET_RADIUS_MISMATCH`、`CHAMFER_MISSING`、`CHAMFER_SIZE_MISMATCH`）并保持未倒角平光板人工复核兼容；自动将实测圆角、倒角与螺纹规格写入 GB A3 矢量 PDF（零重叠）及 8 图层 CAD `.dxf`。
- **装配体 3D 干涉红区高亮与 2× 高清 PNG 合成截图**（`src/core/occ_assembly.py`、`web/workbench/viewer-3d.js`、`run_web.py`）：仅在存在静态或运动工位干涉时提取真实 3D 布尔交集网格写入 `clash_overlays`（干净装配零开销），3D 视窗以半透明深红实体 + 穿透深度常显红框高亮隐蔽内部碰撞并显示 HUD 红色体积告警徽标，工具栏新增 `🔴 干涉高亮` 开关与 `📸 截图 PNG` 一键 2× 分辨率合成导出（含坐标轴/测距/干涉层）。

### Changed — 超大核心模块按职责拆分与开源文档同步 (P2)
- **三大超大模块职责解耦（100% 门面向后兼容，零循环依赖）**：
  - `src/core/occ_acceptance.py`（3,319 → 1,485 行）抽离 `occ_step_measurement.py`、`occ_req_parser.py`、`occ_completeness_audit.py`；
  - `src/drawing/gdt_engine.py`（2,648 → 698 行）抽离 `gb_tolerance_standards.py`、`part_dim_extractor.py`；
  - `src/core/workbench_language_design.py`（2,384 → 985 行）抽离 `language_design_facts.py`、`language_design_search.py`、`language_design_delivery.py`。
- **开源文档与架构导览同步**：全面刷新 `docs/项目现状与下一步.md` 至 2026-12-19 能力矩阵与模块化架构，更新 `README.md`、`README_WORKBENCH.md` 并在 `CONTRIBUTING.md` 补齐模块职责导览表。

## [4.6.0] - 2026-12-19 — R9–R12 工程严谨性体系 + 外部 STEP 离线导入、本地模型自动发现、真实 A-A 剖视图、可编辑 DXF 与装配工程图

### Added — 零云端额度离线实用能力与 2D CAD 工程图全面升级 (P0)
- **外部 `.STEP/.STP` 一键导入与离线体检/出图闭环**（`src/core/step_importer.py`、`run_web.py`、`web/workbench/viewer-3d.js`）：新增 `POST /api/workbench/import-step`（支持原始字节流与 Base64/文本 JSON，零 `python-multipart` 依赖、严格校验 ISO-10303-21 结构、50 MB 上限与防路径穿越）及 3D 视窗拖拽/点击导入，导入后直接联动 3D 剖切测距、离线 OpenCASCADE B-rep DFM 体检与一键 A3 工程图导出。
- **本机免费大模型（Ollama / LM Studio）一键自动发现**（`src/core/model_adapters.py`、`run_web.py`、`web/workbench/ai-settings.js`）：新增免 Key `lmstudio` 服务商与 `GET /api/workbench/ai-local-models`，严格限制本机回环地址并绕过系统代理探测 Ollama (`/api/tags`) 与 LM Studio (`/v1/models`)，支持 1 键套用本地模型及 429 云端限流时的离线切换引导。
- **真实 OpenCASCADE `A-A` 截面剖视图 + 可编辑分层 AutoCAD `.dxf` 导出**（`src/drawing/dxf_drawing.py`、`src/drawing/production_drawing.py`、`web/workbench/gdt-drawing.js`）：通过 OpenCASCADE 实时平面切片与旋转 45° 半开区间扫描线裁剪，自动生成绝不侵入通孔/沉孔/盲腔的精确 GB/T 17453 剖面线与零重叠 `A-A` 剖视图；同步输出 8 标准图层（`BORDER`/`OUTLINE`/`CENTER`/`SECTION_CUT`/`SECTION_HATCH`/`DIM`/`GDT`/`TEXT`）可编辑 ASCII DXF R12 工程图及 `GET /api/workbench/production-drawings/{drawing_id}/dxf` 下载与结构自检。
- **多零件 GB A3 装配工程图 + 爆炸序号引出 + BOM 明细栏**（`src/drawing/production_drawing.py`、`src/core/factory_release_pack.py`、`run_web.py`）：新增 `render_assembly_drawing_pdf()` 与 `POST /api/workbench/assembly-drawing`，一键输出含主视图、爆炸等轴测序号引出、GB/T 10609.2 明细栏与装配检验状态的 A3 PDF 与可编辑 DXF，并支持随工厂 6 件套 ZIP 同步打包及 DXF 完整性核验。

### Added & Fixed — R9–R12.8 四轮系统级工程严谨性与跨结构泛化升级（完整封入桌面版）
- **R9 工程质量与独立真值**：补齐孔阵绝对坐标/起点/中心线/对称验收（`occ_acceptance.py`）、实测工程图孔距/中心线/坐标表标注、未确认制造工艺阻断正式放行、零依赖 Gmsh 3D 布尔对称差独立真值器（`benchmark_oracle.py`），以及永久反例回归库扩充。
- **R10 加工方向与材料真源**：消除未知/空材料静默回退 `Q235`、补齐非等距孔组链式实距标注防编造、六向盲孔/沉孔/型腔进刀方向硬拦截（`*_DIRECTION_MISMATCH`）、统一自然语言工程约束解析器（`nl_constraint_parser.py`）与未授权修饰特征拦截（`UNREQUESTED_MODIFIER_FEATURE`）。
- **R11 通用工程约束体系**：无损拆解复合牌号与五字段独立签审/工艺冲突拦截、统一约束 IR 原文偏移溯源（`aimr.constraint_ir.v1`）、GB/T 1804 工程图精度与公差联动、正反面/多方向孔槽独立分组标注不混并。
- **R12.1–R12.7 + Stage 2 通用收口**：`schema.py`/`instruction_autofix.py` 原生支持绕全局 Z 轴回转保向自动修复与阶梯轴逐段外径/段长/轴向区间/同轴度验收；`references.py`/`occ_builder.py`/`compiler.py` 补齐跨平面支座局部坐标系、悬空合并拦截（`DISJOINT_MERGED_BODY`）与多向孔轴；`nl_constraint_parser.py` 检出未识别尺寸；`gdt_engine.py` 实测 B-rep 几何优先零件分类与按精密公差作用域分流孔/轴段分组；Stage 2 修复等长阶梯轴子句偏移冲突、双立墙同轴孔逐壁段 `span_mm` 绑定（`HOLE_SPAN_MISMATCH`）、中英文沉孔与盲腔深度统一解析及 Windows 评测工作目录工具（`tools/benchmark_workspace.py`）。

## [4.5.1] - 2026-12-14 — R8.1–R8.6 孔阵/特征完整性验收、全入口 AI 统一、来源管理、交付一致性与七模型实测

### Added & Fixed — R8.1–R8.6
- **R8.1 普通孔组、阵列数量及特征完整性验收**（`src/core/occ_acceptance.py`、`occ_builder.py`、`ai_protocol.py`、`drawing_planner.py`）：新增 2D 矩形/四角孔阵（`rect_grid`）、1D 线性孔阵（`linear_array`）、普通计数孔组（`hole_group`）、同轴沉头阶梯孔（`counterbore`）及 `audit_instruction_completeness`（展开 `hole`/`pattern`/`mirror` 同独立 STEP B-rep 逐径比对，拦截 `FEATURE_COMPLETENESS_MISMATCH` 与 `FEATURE_SKIPPED`）。
- **R8.2 AI 运行错误修复与全入口配置统一**（`src/core/model_adapters.py`、`part_intake.py`、`workbench_ai_settings.py`、`workbench_open_domain.py`、`workbench_drawings.py`、`workbench_assembly_layout.py`、`stl_views.py`、`run_web.py`）：补齐 `provider_requires_key`，修复零 Key `ollama` 请求头与误拒缺陷及非标准 `{"error": ...}` JSON 解析崩溃，建立唯一 `_resolve_ai_config` 统一接管全部 11 个 AI 入口并强化 `custom` 主机密钥隔离。
- **R8.3 工程图尺寸完整性与设计参数来源管理**（`src/core/drawing_planner.py`、`workbench_drawings.py`、`workbench_language_design.py`、`ai_protocol.py`）：新增 `audit_drawing_dimension_completeness` 拦截缺失关键尺寸（`DRAWING_DIMENSION_MISSING`），统一 5 级参数来源台账（`user_explicit`/`drawing_explicit`/`derived_exact`/`handbook_default`/`ai_inferred`）并阻断未确认推测参数。
- **R8.4 交付包完整性与版本一致性复核**（`src/core/factory_release_pack.py`、`run_web.py`、`web/workbench/project-workspace.js`）：新增未登记文件拦截（`unlisted_files`）、6 目录/BOM/DFM 交叉复核、ZIP ↔ 目录索引 ↔ SQLite 不可变版本 ↔ SQLite 产物台账四方校验，以及 `GET /api/workbench/projects/{project_id}/deliveries/verify`。
- **R8.5 错误模型反向测试库 & R8.6 七模型真实 CAD 横向评测**：新增冻结 16 类缺陷模型库（`tests/fixtures/bad_models_r85.json`，16/16 精确拦截、0% 误放行 + 3/3 正向对照全通）；完成 7 模型真实 CAD 横评（`Sage-S2.1-Flash`/`Sage-A1.5`/`intern-s2`/`Agents-A1` 均 4/4 全过，`qwen3.8-27b` 文本 3/3 全过，0 例静默错件放行）。

## [4.5.0] - 2026-12-13 — R1–R7 全链路工程工作台（版本库、一键交付闭环、11 服务商多模型故障转移与铸件轮廓升级）

### Added — R6 工程交付闭环 & R7 多模型适配层
- **R6 工程交付闭环**（`src/core/factory_release_pack.py`、`run_web.py`、`web/workbench/project-workspace.js`、`web/workbench/release-pack.js`）：
  - 新增 `POST /api/workbench/projects/{project_id}/versions/{version}/deliver`、`GET /api/workbench/projects/{project_id}/deliveries` 与 `GET /api/workbench/release-packages/{package_id}/verify`。
  - 直接从 R5 SQLite 不可变 `design_versions` 的 STEP BLOB 导出交付（即使磁盘原始 `output/occ_builds/.../*.step` 已删仍可交付），自动生成 GB A3 矢量工程图 PDF、OpenCASCADE B-rep DFM 体检、ERP EBOM/MBOM、`DELIVERY_TRACEABILITY.json` 溯源回执与脱敏 `INSTRUCTION_V{n}.json`，并写入项目 `artifacts` 交付记录。
  - 落盘自动重开执行 `verify_release_package_zip`（CRC-32 + `RELEASE_MANIFEST.json` 逐文件字节数/SHA-256 + `.step`/`.pdf`/`.csv` 文件头自检）；`DRAFT`/`DAMAGED` 版本硬拒，非 `PASS` 版本绝不误标为 `READY_FOR_MANUFACTURING`。
- **R7 多模型统一适配层**（`src/core/model_adapters.py`、`src/core/workbench_ai_settings.py`、`src/core/part_intake.py`、`src/core/drawing_planner.py`、`web/workbench/ai-settings.js`）：
  - 内置 11 个 OpenAI 兼容服务商（`discovery` 含 7 个多模态预设、`deepseek`、`qwen`、`moonshot`、`zhipu`、`siliconflow`、`openai`、`gemini`、`openrouter`、`ollama`、`custom`）及 `GET /api/workbench/ai-providers` 能力目录。
  - 内置 SSRF 与回环/HTTPS `base_url` 守卫、按模型请求方言（`o1/o3/o4-mini/gpt-5`、`deepseek-reasoner`、`qwen3`、`ollama` 零 Key）、HTTP 400/422 安全参数自动降级、`reasoning_content` 兜底解析，以及 HTTP 429/5xx/404/超时跨模型自动故障转移（HTTP 401/403 严格不切换），并保持旧版 3 字段 DPAPI 加密文件 100% 向下兼容。
- **R1–R5 全链路整合**（`occ_acceptance.py`、`workbench_language_design.py`、`project_store.py`、`language-design.js`、`project-workspace.js`）：
  - 建后 STEP 验收修模防过期状态、语言设计短答引导与无效输入保留纠错、SQLite 不可变版本库（保存/比对/回滚/派生分支/防篡改）全部合入工作台主线。

### Added & Fixed — 复杂铸件工程图轮廓与内核对齐
- 草图求解器新增 `arc(radius)`、`rounded_polygon`、`tangent_hull` 与反向圆弧自愈（`heal_inverted_path_arcs`），修复 OpenCASCADE float64 弦中垂线圆心投影精度及传统 `plane="front", start_offset=0` 顶面切除方向对齐，补充跨视图内腔壁厚偏移识别规则（不误判为矛盾尺寸）。

## [4.4.4] - 2026-12-13 — 高阶工厂工程图泛化升级（逐体空切拦截、沉孔门禁、跨视图矛盾拒猜与键槽轴向验收）

### Fixed — 高阶工程图 L1 拦截与基准面提示纠偏
- **逐体 L1 空槽区切空拦截**（`src/core/compiler.py`）：`datum_cut_envelopes` 改为逐一核对每个增材实体的独立 3D 包围盒（`body_boxes`），在不增加误报的前提下精准拦截落入 U/L 型凹槽空腔内的切空孔与切空槽。
- **锥形沉孔深度冲突拦截**（`src/core/instruction_autofix.py`）：新增 `COUNTERSINK_DEPTH_CONFLICT`，禁止在 `countersink`（锥形沉孔）上静默丢弃 `cs_depth`/`cb_depth`，直接拦截并指引圆柱平底阶梯沉头孔改用 `type="counterbore"`。
- **全局轴向与沉孔提示纠偏**（`src/core/llm_client.py`、`src/core/drawing_planner.py`）：修正 `SYSTEM_PROMPT_V2` 中易把 `+Z` 顶面键槽与竖直孔误写成 `plane="top"` 的提示，按 X/Y/Z 轴向给出清晰映射；`BLUEPRINT_SYSTEM_PROMPT` 优先遵照图纸显式坐标系。

### Added — 跨视图尺寸链矛盾拒猜守卫 & 平键槽独立 STEP 验收
- **跨视图尺寸链矛盾拒猜守卫**（`src/core/drawing_planner.py`）：`BLUEPRINT_SYSTEM_PROMPT`、`normalize_blueprint` 与 `fast_mode` 新增跨视图算术一致性校验（`dimension_conflicts`），发现矛盾尺寸（如主视总高 56 vs 侧视 12+40=52）直接返回 `features: []` 与 `review_reasons` 暂停建模、绝不猜测。
- **平键槽/矩形槽跨轴与槽底绝对高程验收**（`src/core/occ_acceptance.py`、`src/core/drawing_planner.py`）：`blueprint_to_geometry_requirements` 自动提取平键槽的切入轴向、平面范围与槽底高程 `level_mm`；`evaluate_step_acceptance` 跨轴检出 90° 错面键槽并反馈精准修模指引。
- **高阶工厂工程图实测与全新留出盲测**：冻结 5 题 Round-2 工厂图（沉头孔底板、平键槽阶梯轴、双耳 U 座、全剖视液压阀块、尺寸矛盾图）回归中，`kimi-k3.1-pro` 3/3 修复收敛（几何均 `0.0 mm³`、矛盾图 `asked`），`qwen3.8-27b` 沉头板与键槽轴均 `0.0 mm³`；全新未见过 3 题 Round-3 留出集（SHA-256 `f8b46bda...`）上 `kimi-k3.1-pro` **3/3 全过**（倒 T 沉头+侧孔支座 `0.0 mm³`、右轴段键槽轴经新验收 1 轮多模态修模至 `0.0 mm³`、阶梯法兰 `40 vs 15+20` 矛盾精确拒猜），`qwen3.8-27b` 键槽轴亦由新验收 1 轮修模归零。

## [4.4.3] - 2026-12-13 — 前端建后 STEP 验收修模面板 + 读图 L1 拦截与多模态闭环修复

### Fixed — OpenCASCADE 跨面坐标与 L1 空切/遮挡通孔拦截
- 修复 `src/core/occ_builder.py` 的 `_make_mapper_for_feature` 忽略 `from_plane=True` 的坐标映射缺陷：`top` 平面 `from_plane=True` 严格映射 `(u, v, w) -> (u, start+w, v)`（世界 `(X, Y, +Z)`），`right` 平面映射 `(start+w, u, v)`（世界 `(X, Y, Z)`），与 SolidWorks `cut_profile_from_plane` 及 `compiler.py` 完全一致，彻底消除 L 型立板侧孔误切至 `-Z` 空气的问题。
- 在 `src/core/compiler.py` 新增两项 L1 静态几何拦截：
  - `DATUM_HOLE_NO_INTERSECTION`：拦截无面引用基准面孔朝实体外空切；`instruction_autofix.py` 仅对几何等价的贯穿通孔（`through=True`）自动翻转 `reverse`，盲孔空切严格保留为 L1 硬错误不猜顶/底面。
  - `THROUGH_HOLE_BURIED_BY_UPPER_BOSS`：拦截放置在较低台阶面（如 `on="F1.top"`）却被上层凸台覆盖的同轴通孔，直接指引改用最高顶面（如 `on="F2.top"`）。

### Added — 自由零件工坊前端 STEP 验收修模卡片 & 读图多模态验收闭环
- 新增前端纯逻辑与 XSS 安全渲染模块 `web/workbench/occ-acceptance.js` 并接入 `viewer-3d.js`、`run_web.py` 与 `style.css`：默认勾选建后自动重开 STEP 验收（零额外 AI 消耗），可选自动偏差修模（上限 2 轮），直观展示实体数/主轴/三向外形/孔与盲腔/剩余壁厚、每条偏差修正指引、初版 vs 修模后并排对比及一键「按实测偏差 AI 修模」「重新验收 STEP」按钮。
- 新增 `drawing_planner.blueprint_to_geometry_requirements()`，将工程图 Stage-1 视觉蓝图自动转为结构化 `geometry_requirements` 并随 `/api/llm` 返回前端；`POST /api/workbench/occ-build-verify` 支持传入 `read_id` / `page`，在建后 STEP 实测不符时自动调取原工程图与实测偏差驱动多模态视觉修模（`drawing_planner.repair_instruction_multimodal`）。
- 4 厂商多模型横向文字盲测（`deepseek-chat` 8/8、`kimi-k3.1-pro` 8/8、`qwen3.8-27b` 6/8、`intern-s2` 5/8，32 次 0 静默错件）及冻结 5 图 GB 工程图盲测后，针对 `kimi-k3.1-pro` 读图失败的 `D2_SteppedFlange` 与 `D4_LBracket` 进行独立目录定向回归（`output/regression_drawing_v443_20261213`），两题均收敛至独立 OpenCASCADE 布尔对称差 `0.0 mm³`。

## [4.4.2] - 2026-12-13 — 盲孔/盲槽深度精度修复 + 独立 STEP 自动验收与偏差修模闭环

### Fixed — 盲切/盲孔几何精度与语义修复
- 正式修复开源 OpenCASCADE 内核（`src/core/occ_builder.py`）盲孔、盲槽、切除阵列及斜向非贯穿切削的 0.5 mm 过切缺陷：非贯穿切削均按给定 `depth` 精确截断（`lead = 0.0`），仅贯穿切削保留余量。
- 放宽浅锥形沉孔（`countersink`）最小锥高钳位（`0.5 → 0.05 mm`），消除浅锪窝过切。
- 修复 `src/core/schema.py` 中 `op:"hole"` 显式指定 `depth` 却省略 `through` 时默认按通孔打穿的历史语义问题（未显式传 `through` 时按 `depth is None` 推导）。

### Added — 建后独立 STEP 几何验收与有界 AI 修模闭环
- 新增独立 B-rep 几何验收模块 `src/core/occ_acceptance.py`：不依赖 AI 特征树，直接重开导出的 `.STEP` 实体，基于 3D 体点内外探测与外法向射线检测实测实体数、主轴方向、外包络、外圆台阶、矩形盲腔深度与底厚、孔位/孔径/通盲性/穿底/盲深、最小剩余底厚、孔边距、孔间壁厚与盲腔侧壁厚；未覆盖项（圆角/倒角/真实牙型/斜孔等）诚实标入 `review_items`。
- 建后验收硬门禁接入 `occ_builder.build_part_occ` 与 `POST /api/workbench/occ-build`：实测几何不符时强制 `accepted = false`，绝不静默通过。
- 新增 `ai_protocol.build_and_verify_with_repair`、独立复验接口 `POST /api/workbench/occ-accept` 与偏差驱动修模接口 `POST /api/workbench/occ-build-verify`（上限 2 轮，完整保留原始需求、初版失败记录与每轮修模回执）。
- 第二轮全新冻结盲测集（8 题，`DeepSeek / deepseek-chat`）8/8 全部通过，5 个导出 `.STEP` 经独立 OpenCASCADE 布尔对称差校验均为 `0 mm³`（含 `R2_F3` 初版穿底偏差 `1745.94 mm³` 经 1 轮实测偏差修模归零）；首轮旧题 `F2` / `F3` 专项回归均达 `0 mm³`。

## [4.4.1] - 2026-12-13 — 建模确认与装配检查修复

- AI 方案仍需确认时，工坊保留原草稿，暂停手动、全自动和批量建模。文字追问会拒绝把孔径、否定句或范围条件写成确定板厚。
- 合并嵌套方案时保留外层单位、缺失尺寸与复核要求。未明确毫米或存在冲突时暂停建模。
- 工作台和工厂交付包同时检查初始姿态、运动工位与配合。行程中的碰撞、布尔计算失败和未检查工位会阻止通过。报告新增 `motion_status` 和 `overall_status`，原 `interference_status` 仍只描述初始姿态。
- 同轴和螺栓圆配合从装配后的圆柱面测量轴线位置及夹角。无法取得唯一轴线时标为待复核。

## [4.4.0] - 2026-12-12 — 零 Python 一键安装包 + 跨模型统一建模协议 + 多轴装配/运动行程/宏模板

### Added — 三大核心软件工程与建模能力跃升
- **零 Python 真正软件化交付（阶段 A）**：
  - `tools/build_windows_installer.py` 升级支持一键拉取 Python `3.13.6` 嵌入式运行时与 `cp313-win_amd64` ABI 锁定离线 wheelhouse，自动生成 `python-embed/sitecustomize.py` 并同步 `gmsh-4.15.dll`（修复 `.data/data/lib/` 在 `--target` 下缺失问题），内置清空 `PATH` 零 Python 端到端验机门禁（`--verify-standalone`）。
  - 正式产出非管理员一键安装程序 `AIMR_Setup_v4.4.0_win64.exe`（`lzma2/max`）、免安装独立包 `AIMR_Standalone_v4.4.0_win64.zip` 及轻量便携包与 `SHA256SUMS_v4.4.0.txt`。
- **跨模型统一 AI 建模协议漏斗（阶段 B）**：
  - 新增 `src/core/ai_protocol.py` 固化 `INTAKE_PARSE → CLARIFY → SPEC_CONFIRM → AUDIT_REPAIR (≤2 轮) → BUILD` 5 阶段状态机与规格确认卡；对非毫米单位、字段单位混写、缺参 `review_reasons` 与 `out_of_scope` 严格拦截不猜数。
  - 加固 `src/ai/instruction_schema.py` 的 `parse_json_object()`（剥离 DeepSeek/QwQ `<think>/<reasoning>` 推理标签、`//` 与 `/* */` 注释、围栏优先与截断拒收），统一收敛 `part_intake.py`、`src/ai/llm_client.py`、`src/core/llm_client.py` 与 `/api/llm`，新增离线诊断接口 `/api/workbench/ai-protocol/normalize` 及 18 组跨模型离线黄金回放套件。
- **复杂零件多体布尔、多轴配合、运动行程扫掠与跨结构宏模板（阶段 C）**：
  - `src/core/schema.py` + `src/core/occ_builder.py` 新增显式多体布尔原语 `subtract_body` / `intersect_body`、三轴/相交边圆角选择及 `fillet_diagnostics` 诊断。
  - `src/core/occ_assembly.py` 新增多轴参数化配合求解器（`axis_align` / `face_coincident` / `bolt_circle_align` + `mate_report` 残差回执）与多工位刚体运动行程干涉扫掠（`motion_joints`），内置 24 件截止止回阀支持 `0–12 mm` 5 工位行程扫掠（`CLEARANCE_OK`）及 WebGL 3D 视窗实时行程滑块（`#occMotionSlider`）。
  - 新增 `src/core/parametric_macros.py`（`/api/workbench/macros`），提供 4 套可跨结构复用的工业宏模板（标准法兰连接组、阶梯轴-轴承座-退刀槽配合组、填料函压盖密封组、带加强筋安装凸台特征宏）。

### Fixed
- 修复 `part_intake.py` 追问字段名防串写校验（HTTP 422 拦截不同字段名回答并保留原草稿）及 SSE 流式解析遇非 JSON 心跳块崩溃问题。
- 修复 `启动桌面版.bat` / `启动工作台.bat` / `workbench_doctor.py` 未优先识别嵌入式 Python 运行时的问题，并封堵 `INSTALLER_STAGE_MANIFEST.json` 的构建机绝对路径泄漏。
- 合并 2026-12-12 前置稳定性加固（薄层干涉检出、螺纹声明几何复核、跳过圆角门禁、启动器安全复用、全屏预览与隔离数据目录文字建模闭环）。

## 2026-12-12 · v4.3.0 本地维护（已并入 v4.4.0）

- 文字建模支持将已确认的安装板和圆法兰直接生成 STEP、在 3D 视窗检查并带入工坊继续编辑。修复用户数据目录独立时的确认错误。
- 修复薄层重叠漏检。单独报告未检查、失败、待复核、已声明的螺纹配合和实际干涉。交付包核对建模回执和可制造性检查结果。
- 修复连续生成时旧下载链接或旧预览串到新任务、长文件名挤出视窗的问题，增加全屏预览。
- 启动器根据工作区和代码指纹复用服务，保留旧进程。打包验证覆盖解压后启动 HTTP 服务、追问、确认、导出、校验下载及关闭服务。

## [4.3.0] - 2026-12-10 — 「晴空绘境」二次元插画风双主题 + 卡通小机器人吉祥物 + 引导与启动闪屏精修

### Added — 全离线零 CDN 视觉体验全面升级
- **原创二次元晴空海岸·卡通建模小机器人视觉资产** (`web/workbench/hero-anime.jpg`, `assets/hero_anime.jpg`)：
  - 结合明朗晴空钴蓝、白云碧海、窗边粉花与手握绘图笔、托举青色全息齿轮的珍珠白卡通小机器人吉祥物，全程本地离线加载，无外部 CDN。
- **双主题一键切换体系** (`web/workbench/theme-anime.css`, `web/workbench/theme-switcher.js`)：
  - 默认启用 **「🎨 晴空绘境 · 二次元插画风」**（深海蓝干净线稿、微玻璃卡片、柔和天蓝投影、深海蓝侧栏+暖金选中条、晴空渐变主按钮），并支持顶栏一键切回 **「📐 经典工业蓝图」**（持久化至 `localStorage['aimr_theme']`）；
  - WebGL 3D 视窗 (`web/workbench/viewer-3d.js`) 监听 `aimr:themechange` 自动同步柔和晴空浅蓝清屏底色。
- **首次启动 3 步引导弹窗 & 桌面启动闪屏精修** (`web/workbench/onboarding.js`, `tools/desktop_shell.py`, `run_web.py`)：
  - 引导弹窗新增小机器人晴空横幅、3 步圆点进度胶囊、无中转站 AI 额度离线畅玩提示，以及第 3 步 **「🔥 一键体验 24 件截止止回阀 3D 装配」** 快捷按钮；
  - 桌面壳启动闪屏离线 base64 嵌入卡通小机器人晴空横幅（缺图自动回退晴空 CSS 渐变）。

### Fixed
- 修复 Windows 下 `mimetypes` 将 `.js` 注册为 `text/plain` 的静态 MIME 偏差（`run_web.py` 显式注册 `application/javascript` 与 `text/css`）。
- 修复全新数据目录并发请求 `/api/workbench/projects` 时 SQLite `PRAGMA journal_mode=WAL` 并发初始化导致的 `database is locked` 500 错误（`src/core/project_store.py` 改为带锁单次初始化 + 15s `busy_timeout`，10 线程并发零报错）。
- 优化引导弹窗不透明度、背景高斯模糊 `::backdrop`、底部按钮水平排布及工坊顶部吸顶栏防遮挡留白。

---

## [4.2.0] - 2026-12-10 — 截止止回阀 24 件全装实战驱动 7 项核心升级

### Fixed & Added — 来自真实 11 种零件 / 24 实例截止止回阀实战的 7 项硬修复与升级
- **#1 修复 OpenCASCADE 圆截面 360° 旋转体 C++ 崩溃与吞体缺陷 (`src/core/occ_builder.py`, `opencascade_gmsh_v4.2`)**：
  - 非放样圆形截面改用原生解析 `occ.addCircle(..., zAxis=...)`（替代 4 段圆弧拼圆），彻底消除手轮圆环 `revolve 360°` 后融合轮毂触发 C++ 空指针访问崩溃 (`0x00000010`) 及融合辐条吞噬环体的缺陷；`_fuse_into_solids` 新增 3D 包围盒预判跳过不相交实体，避免无效 BOP。
- **#2 多零件合图「多框同件合组 + 2× 高清切片拼图 + COTS 国标直出」 (`src/core/workbench_drawings.py`, `web/workbench/batch-parts.js`, `run_web.py`)**：
  - `crop-batch` 支持单件最多 6 个分散视图框 (`boxes: [...]`) 合并拼成一张带边界框的 2× Lanczos 高清多视图合页（专治 L 形分散排布的阀体/阀盖及 8–12 px 极小尺寸字号）。
  - 自动识别 BOM 中的标准紧固件/轴承 (`detect_cots_shortcut` / `detectCotsShortcut`)，标记可直接调用内置国标标准件库。
- **#3 阵列特征全面升级 (`src/core/occ_builder.py`, `src/core/schema.py`)**：
  - `op: "pattern"` 新增支持**加料实体阵列**（如手轮 6 根辐条、阀瓣 4 片十字导向翼），且圆周阵列自动沿源特征所在基准面法向（`X / Y / Z` 或显式 `axis`）旋转，支持侧法兰 `+X` 孔阵一步生成。
- **#4 `revolve` 自动注册参考面状态 (`src/core/occ_builder.py`, `src/core/schema.py`)**：
  - Schema v2 与 OpenCASCADE 内核允许 `"on": "REV1.top"` 直接引用旋转体端面，告别手算绝对 Z 偏移；`fillet`/`chamfer` 新增 `z=<高度>`、`circular_edges`/`seam` 与 `edge_kind` 选边，并改为失败安全保留原实体 (`removeVolume=False`)。
- **#5 螺纹副感知布尔干涉分级引擎 (`src/core/occ_assembly.py`, `web/workbench/viewer-3d.js`)**：
  - 自动区分「真实结构碰撞（红灯阻断）」与「正常螺纹副啮合（蓝标提示，如螺柱↔底孔、M25 阀杆↔阀盖、螺柱↔螺母）」；24 件截止止回阀精确报告 `CLEARANCE_OK`（`0` 结构干涉 + `18` 处螺纹啮合），同时仍能捕获真实内部穿墙碰撞。
- **#6 分层同轴爆炸图与声明式轴向贴面 (`mate_to`) (`src/core/occ_assembly.py`)**：
  - 取消对 `explode_dir` 的强制单位化，新增 `explode_mm` 与同轴自动分层爆炸，多层装配体不再粘连；新增 `mate_to` (`on_top`/`under_bottom`/`same_bottom`/`same_top`/`center_z`) 辅助隐蔽内部件精确堆叠。
- **#7 内置「🔥 24 件截止止回阀」一键纯开源 3D 装配演示**：
  - 在 3D 视窗工具栏新增一键加载 `feed_check_valve` 预设（24 实例，31.54 kg，零 SolidWorks 依赖），直接体验分层爆炸、XYZ 剖切看内部阀座/阀瓣/阀杆与 3D 测距。

---

## [4.1.0] - 2026-12-10 — 纯开源 3D CAD 全特征补齐 + 开源多件装配干涉 + 专业 3D 工程视窗

### Added — 零 SolidWorks 日常机械建模能力跃升至 90%+ 工程覆盖
- **全 18 类 OpenCASCADE 高级特征 100% 补齐** (`src/core/occ_builder.py`, `opencascade_gmsh_v4.1`)：
  - 新增 `shell`（原生 `addThickSolid` 抽壳与智能开口面匹配）、`mirror`（面引用/三基准面镜像并融合）、`loft`（多截面放样 + 薄壁空心管道/方圆过渡）、`sweep`（3D 直线+圆弧空间脊线扫描 + 空心管弯头）、`rib`（斜向三角形/多边形加强筋）、`helix`（3D B 样条螺旋扫描，支持弹簧加料与螺纹切除）、`angled`（任意倾角斜基准面拉伸/切除），以及邻面精确解析的原生 `chamfer` 倒角。
- **纯开源多零件 3D 装配与精确布尔干涉检测引擎** (`src/core/occ_assembly.py`)：
  - 支持将多件 `.STEP` 与 Schema v2 JSON 零件按刚体位姿 (`pos_mm`, `rot_deg`) 在纯开源 OpenCASCADE 中装配合并，导出组合 `.STEP` 与分件着色 WebGL 网格（含爆炸向量）。
  - 内置基于 `occ.intersect` 的两两 B-rep 精确布尔干涉检测，返回零干涉 (`CLEARANCE_OK`) 或精确干涉体积 (`mm³`) 与碰撞包络。
  - 新增 REST 接口 `POST /api/workbench/occ-assembly/build` 与 `GET /api/workbench/occ-assembly/{asm_id}/file/{step|mesh}`，内置「45# 阶梯轴 + 6208 轴承 + 6061 轴承法兰座」3 件套一键演示装配。
- **专业工程 3D 交互视窗升级** (`web/workbench/viewer-3d.js`, `run_web.py`)：
  - 新增片元着色器实时 **XYZ 剖切平面**（剖面滑块 + 暖红内部背面高亮着色）。
  - 新增 **3D 顶点/棱边吸附点选测距**（双点投影拾取、屏幕虚线标尺、实时 `D / ΔX / ΔY / ΔZ` 读数）。
  - 新增叠加 HUD 层 **实时旋转 3D XYZ 坐标轴 (Triad Gizmo)**。
  - 新增 **60 FPS GPU 多零件爆炸视图滑块 (`0–150%`)**、零件彩色图例点击高亮及干涉告警徽标。

### Fixed
- 修复 Windows `pythonw.exe` 无控制台模式下启动桌面快捷方式触发 Uvicorn `sys.stdout.isatty()` 为 `None` 的闪退问题（`tools/desktop_shell.py` 增加 `ensure_stdio_for_gui()` + `log_config=None` 并在回归测试中锁死验证）。
- 新增专属钛合金齿轮 + 3D 线框立体软件图标（`assets/workbench.ico` 7 档尺寸、`web/workbench/favicon.ico`、`web/workbench/icon.svg`、`assets/aimr_icon_256.png` / `512.png`）。

---

## [4.0.0] - 2026-12-09 — 免费开源公开发布版 (GPL-3.0 Public Release)

### Added — 开源桌面化与零商业软件门槛全面落地
- **阶段 A（纯开源 3D CAD 内核与零 CDN 3D 视窗）**：
  - 新增 `src/core/occ_builder.py`（基于 Gmsh OpenCASCADE 7.x），实现零 SolidWorks 依赖的 Schema v1/v2 三维建模（拉伸/切除/旋转/球体/折弯钣金含 1:1 K 因子展开 DXF/GB/T 6403.5 退刀槽/沉头孔/阵列/圆角倒角），45# 阶梯轴体积与 SolidWorks 2024 实测误差 `0.00 mm³`。
  - 新增 `web/workbench/viewer-3d.js` 零 CDN 纯 WebGL 1.0 交互 3D CAD 视窗（双光源金属着色 + B-rep 棱边叠加 + 2D Canvas 自动回退 + ISO/前/俯/左视图切换）。
- **阶段 B（应用/数据分离 + SQLite 项目库 + 可视化选择器 + 脱敏诊断包）**：
  - 新增 `src/core/app_paths.py`，支持 `AIMR_DATA_DIR`、便携工作区与只读安装目录自动回退 `%LOCALAPPDATA%\AIMR`。
  - 新增 `src/core/project_store.py` 与 `web/workbench/project-workspace.js`：内置 SQLite WAL 项目库、按最新时间倒序分类产物索引、全站 5 处可视化下拉文件选择器，以及带防泄漏门禁的一键脱敏诊断包。
- **阶段 C（Windows 原生桌面窗口壳 + 3 步新手引导 + 3 个内置开源示例）**：
  - 新增 `tools/desktop_shell.py` / `tools/desktop_shell.pyw` / `启动桌面版.bat`：3 级自适应桌面窗口（PyWebView WebView2 → 零依赖 Edge/Chrome `--app=` 独立窗 → 系统浏览器），自动避让端口、关闭窗口自动释放后台服务。
  - 新增 `src/core/onboarding_demos.py` 与 `web/workbench/onboarding.js`：首次启动 3 步新手引导 + 3 个开箱即用开源示例（45# 阶梯轴、Q235 折弯支架、6061 伺服安装板）。
- **阶段 D（SolidWorks 2020–2025 中英文兼容 + 隐私安全更新检查 + 零 Python 安装包体系）**：
  - 新增 `src/bridge/sw_compat.py`：完整兼容 SolidWorks `2020 (v28)` ~ `2025 (v33)` 中英文安装探测、基准面别名自适应与 GB/ISO/ANSI 图纸模板分级回退。
  - 新增 `src/core/update_checker.py` 与 `web/workbench/update-badge.js`：按需触发的 SemVer GitHub Releases 更新检查（零遥测、支持 `AIMR_OFFLINE=1`、仅允许 `https://github.com/` 官方链接）。
  - 新增 `installer/AIMR_Setup.iss` 与 `tools/build_windows_installer.py`：免管理员单用户 Inno Setup 6 脚本与零 Python 嵌入式运行时打包流水线。
- **阶段 E（开源治理、隐私门禁与 GitHub Actions 自动发版）**：
  - 新增 `LICENSE`（GNU GPL v3.0）、中英双语 `README.md`、`CONTRIBUTING.md`、`SECURITY.md`、`CHANGELOG.md`、强化 `.gitignore` 与发布包个人路径隐私过滤门禁。
  - 新增 `.github/workflows/ci.yml`（全量零 COM Python + Node UI + 安全门禁 CI）与 `.github/workflows/release.yml`（打 Tag 自动在 Windows Runner 编译 Inno Setup `.exe` 安装包与便携 ZIP 并生成 SHA-256 校验清单）。

---

## [3.9.0] - 2026-12-08 — 车间级生产工程图与 GB/T 1800.2 GD&T 引擎
- 新增 `src/drawing/gdt_engine.py`（ISO 286-2 / GB/T 1800.2-2020 Ø3–500 mm 精确公差表、3-2-1 基准体系与防重叠 A3 排布）与 `src/drawing/production_drawing.py`（零 COM GB A3 矢量 PDF 三视图投影 + 矢量 ISO 1101 形位公差框格 + 5:1 越程槽/1:1 DXF 附图；同步支持 SolidWorks 关联 `.SLDDRW`）。
- 工厂 6 件套打包新增 `auto_generate_drawings=True` 闭环，自动补齐车间级生产 PDF。

## [3.8.0] - 2026-12-08 — 真实国标 COTS 标准件库与一键工厂 6 件套发布包
- 新增 `src/core/cots_standard_parts.py`（7 大国标紧固件/轴承/平键/挡圈家族与夹紧长度自动配对）与 `src/core/factory_release_pack.py`（标准 `01_Native_CAD`~`06_DFM_Receipt` 6 目录 ZIP + Excel 无乱码 EBOM/MBOM + 自动 B-rep DFM + SHA-256 清单）。

## [3.7.0] - 2026-12-08 — 生产级 SolidWorks 制造原语（实机双件验收 2/2）
- 新增 `src/core/manufacturing_primitives.py` 及 Schema v2 `sheet_metal_base` / `shaft_undercut` 与顶层 `manufacturing` 制造元数据；在 SolidWorks 2024 实机验证 45# 阶梯轴（2.9249 kg + 19 项自定义属性）与 Q235 折弯支架（原生 `CreateDefinition(swFmBaseFlange)` + 1:1 展开 DXF `100.461 mm` 零误差）。

## [3.6.0] - 2026-12-08 — 5 工艺工业级 DFM 体检引擎
- 新增 `src/validation/dfm_audit.py` 与 `web/workbench/dfm-audit.js`，支持 CNC / 钣金 / 车磨 / 注塑 / 3D 打印 5 类工艺规则预检与 OpenCASCADE STEP B-rep 三维几何扫描。

## [3.5.0] - 2026-12-06 — 独立 3D 静力+模态有限元 (C3D10) 与 FEA 驱动自动改模闭环
- 新增零 SolidWorks Simulation 调用的 Gmsh + SciPy 3D 二阶四面体静力与前 3 阶模态分析引擎、3 级网格收敛门控及 FEA 驱动自动升规重算闭环。
