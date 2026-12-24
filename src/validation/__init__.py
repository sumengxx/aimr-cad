# -*- coding: utf-8 -*-
"""AI Modeling Robot 国标校验层（阶段 4）。

- gb_data：唯一权威数据表（GB/T 5277 / 6403.4 / 1800.2 表 1）
- rules：确定性规则（单位、孔、圆角、公差、封闭尺寸链）
- engine：编排规则，输出 ComplianceReport
- report：报告数据模型与文本/JSON 输出

包初始化不导入 engine，避免与 core.schema 形成循环导入。
"""

__all__ = ["engine", "rules", "report", "geometry", "gb_data"]
