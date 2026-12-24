# Security & Privacy Policy · 安全与隐私政策

## 1. 安全设计边界 / Security Model

AI Modeling Robot Workbench (AIMR) 是一款**本地优先（Local-First）**桌面工程软件，遵循以下安全边界：

1. **仅监听本机回环**：内置 FastAPI 服务默认仅绑定 `127.0.0.1`，不对外网开放；关键操作路由强制校验本地 Origin 与防跨站请求头。**请勿将本地服务端口直接暴露至公网。**
2. **本机密钥加密**：用户可选填写的大模型 API Key 在 Windows 上通过当前账户 **DPAPI** 加密保存于 `.aimr_tasks/settings.bin`，绝不明文写入源码、日志或发布包。
3. **严格文件访问隔离**：所有 STEP/DXF/PDF 扫描、预览、出图与打包接口严格限制在 `output/` 或 `deliverables/`（及 `AIMR_DATA_DIR/output`）目录边界内，拦截 `..` 路径穿越与任意文件读取。
4. **离线与零遥测**：不采集任何用户遥测数据；支持设置 `AIMR_OFFLINE=1` 永久关闭按需 GitHub 版本检查；更新检查永不自动下载或执行远端二进制文件。
5. **脱敏诊断包**：`POST /api/workbench/diagnostics/export` 导出前自动正则擦除 `sk-...`、`Bearer/Basic` 令牌、`API_KEY/PASSWORD` 键值对、邮箱及 `C:\Users\<用户名>`，并通过二次防泄漏门禁扫描后才生成压缩包。

---

## 2. 漏洞反馈方式 / Reporting a Vulnerability

如果你发现安全隐患（例如路径穿越、命令注入、XSS、密钥泄露或权限边界问题），请**不要**在公开 Issue 中直接披露利用细节：

- 请通过 GitHub 仓库的 **Security Advisories（私密安全通告）** 提交报告，并附上最小复现步骤与受影响版本号。
- 如需附带运行环境信息，请使用工作台首页的 **「一键导出脱敏诊断包」**，确认其中不含任何个人密钥与客户 CAD 文件。
- 我们将在 **72 小时内**确认受理，并在修复验证后发布安全更新公告。
