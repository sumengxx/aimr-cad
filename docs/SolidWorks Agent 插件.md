# SolidWorks Agent 插件

通过本地 stdio MCP 裁切机械工程图、生成单件 v3 草稿、预检原生重建和装配，并查询原生验收记录。单件几何验收覆盖从图纸登记并复核的名义几何。

## 接入

在 AIMR 源码目录运行以下命令，生成带当前解释器路径的客户端配置。

```powershell
py -3.13 tools/mcp_server.py --profile full --print-config --resolved
```

将输出中的 `mcpServers` 加入客户端配置。用 `--list-tools` 查看相同 profile 下的工具、资源和提示词。

| Profile | MCP 服务 | 工具 |
| --- | --- | --- |
| `open`（默认） | `ai-modeling-robot` | 原有 21 个零 COM 工具 |
| `solidworks` | `aimr-solidworks-agent` | 8 个 SolidWorks 工作流工具，含 3 个新入口 |
| `full` | `aimr-cad-plugin` 1.0.0 | 双核共 29 个工具、9 个资源和 5 个提示词 |

`--solidworks-agent` 等价于 `--profile solidworks`。PNG、JPG、BMP、TIFF 裁切需要 Pillow，PDF 还需要 PyMuPDF。原生步骤需要 Windows、SolidWorks 和 pywin32。

### 用户工程目录

在命令后加 `--workspace-dir "<工程目录>"`，或在 MCP 进程环境中设置 `AIMR_USER_WORKSPACE`。目录须已存在。客户端的 `--print-config` 会保留选定路径，显式的命令行参数优先。

SolidWorks 工具允许读取授权目录和 AIMR 的 `examples/`、`output/`、需求表及受控图库。装配可以读取仓库 `deliverables/` 中的 SLDPRT。可用 `@workspace/` 和 `@aimr/` 精确指定根。路径穿越和敏感文件会被拦截，符号链接的目标也受路径边界限制。

裁切默认写入授权目录下的 `crops/`，草稿写入 `drafts/<part_id>/`。使用仓库目录时，对应位置在 `output/` 下。配置外部授权目录后，单件和装配的原生任务与交付同样收敛在授权目录下：运行目录为 `.aimr_plugin/runs/agent_<run_id>`，交付目录为 `cad_deliverables/agent_<run_id>`，并在运行目录 `source/inputs/_workspace/` 下冻结外部输入副本，不会污染仓库自身的 `deliverables/`。

## 第一次建模

1. 通过 `solidworks_reconstruct_part` 提示词或 `solidworks_reconstruction_guide` 获取流程。对大图使用 `cad_crop_drawing_region`。网格模式支持 1–4 行列和 0–30% 重叠，方框模式用 `box_norm=[x0,y0,x1,y1]` 指定区域，原点位于左上角。可设 1–4 倍放大与从 1 开始的页码。结果含原图 SHA、页面栅格尺寸和裁切坐标。
2. 调用 `solidworks_init_reconstruction_draft`，传 `source_path`、`part_id` 和 `part_name`。可传已读到的 `known_dimensions`（`id`、`value`、`unit`、`source_view`、`note`）。工具生成 `batch.json`、`requirements.json`、`drawing_audit.json`、`task_requirements.json`。新增草稿先保留未读视图、未知尺寸、关键人工项和空特征列表。
3. 将批次路径交给 `solidworks_preflight_reconstruction`。补齐原图可证实的视图、尺寸、特征和独立测量，再预检至 `ready_for_native`。只有已闭合的计划才有 `preflight_sha256`，改动图纸、计划或执行代码后重新获取。可用现有 `examples/reconstruction_slider7_task_v3.json` 试预检。
4. 获得用户执行授权后，用 `solidworks_get_native_host` 查询 PID、求解进程和待审查记录。将同一批次、指纹、新 `run_id` 和唯一空闲 PID 交给 `solidworks_build_reconstruction`。兼容检查点需在预检与执行传相同的 `resume_checkpoint`。
5. 长任务传 `async_mode: true`。调用返回 `running`、`run_id` 和 `job_pid`，运行目录保存 `agent_job.json`、`worker.log` 和 `worker/` 中的原生状态。之后用同一 `run_id` 查询 `solidworks_read_reconstruction_result`，状态为 `running`、`completed` 或 `failed`。通过结果要求终结会话收据、只读重开和模型 SHA 一致。省略 `async_mode` 保留同步执行。

仓库内原生单件任务复用 `run_reconstruct.py` 的精确进程绑定、共享锁、双守卫、独立检测与重开流程。运行目录为 `output/reconstruction/agent_<run_id>`，交付为 `deliverables/agent_<run_id>`。

## 可编辑装配

用 `solidworks_assemble_editable_unit` 提示词准备计划。计划 JSON 可用原有声明式字段 `name`、`top_parts`、`mates`，并可指定 `source_dirs`（相对计划所在目录，默认同目录）。也可用工作台形状 `{parts, assembly}` 或 `{parts, spec}`，其中每个 `parts` 条目包含 `file`、`quantity` 和 `path`、`sha256`，或把路径与哈希放在 `native` 对象中。指定实例位姿以及同轴、贴合等原生面配合，只固定一个基座。当前可编辑入口接受平铺零件实例，现有刚性子装引擎会固定子装内部零件。

`mode: "preflight"` 离线核对组件存在性、固定状态、配合引用和输入 SHA。到达 `ready_for_native` 后，`mode: "build"` 使用对应指纹、实时 `native_pid` 和新 `run_id` 派发独立子进程（`--_assembly-worker`）。结果依据配合数、配合树重开、便携包引用、干涉及关闭收据。`native_session_guard` 已支持放行直属常驻 `tools/mcp_server.py` stdio 父进程（并在 WMI 受限时自动回退 `psutil` 进程枚举），同时继续拦截无关 Python worker。

> **Windows COM 桌面会话说明**：`GetActiveObject("SldWorks.Application")` 要求 MCP 服务进程与正在运行的 SolidWorks 实例处于**同一交互式 Windows 桌面会话与权限级别**（非交互式隔离终端或 UAC 权限不匹配时，COM 运行对象表不可见，会返回 `MK_E_UNAVAILABLE (-2147221021)`）。无 SolidWorks 或在 Linux / macOS / 非交互 CI 环境下请使用 `--profile open` 纯开源内核。

## MCP 资源

| URI | 内容 |
| --- | --- |
| `aimr://solidworks/reconstruction-guide` | 裁切、脚手架、预检、异步重建与可编辑装配 |
| `aimr://solidworks/v3-batch-contract` | v3 四份 JSON 的字段和闭合规则 |
| `aimr://solidworks/minimal-v3-example` | 单特征长方体四件套模板和现有真实参考批次 |
| `aimr://solidworks/cad-pitfalls` | 大图漏读、回转螺纹、C1 射线、基准符号和固定件 |

## 如何验证效果

用同一模型、同一套新图和相同时间预算，对比直接交给 Agent 操作 SolidWorks 和通过插件操作两组。逐件记录首次原生提交的错误、原生模型及其特征树、保存重开后的独立测量、人工澄清次数和总用时。单独记录建模前的正确阻断与错误阻断，并保留首次失败，再记录修复结果。新图回归与错误率统计以这组对照的实测结果为准。
