# legacy bridge（仅存档）

这些模块是 2026-10-19 前后的旧版建模链路，**已不在主流程中使用**：

| 文件 | 旧职责 | 现状 |
|---|---|---|
| `api_functions.py` | v1 时代的 SolidWorks 原子函数 | 已把 `mm2m/m2mm` 别名到 `core.units`，仅保证可 import |
| `instruction_executor.py` | 旧 `Executor`（吃旧版 `base_feature.sketch`） | 依赖旧 api，未适配当前 Schema |
| `executor.py` | 旧 JSON 执行入口 | 依赖旧 `schema.validate`，运行时会失败 |
| `llm.py` | 旧 LLM 客户端 | 已被 `core/llm_client.py` 取代 |

当前链路：

```
core/schema.py → core/compiler.py → core/builder.py → core/api_functions.py
                                              └→ core/validator.py
```

保留原因：`tools/debug/` 里几个历史诊断脚本还引用 `legacy.api_functions`。
如果确定不再需要这些诊断脚本，整个目录可以删除。
