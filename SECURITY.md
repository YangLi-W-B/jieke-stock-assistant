# 安全策略（Security Policy）

## 支持版本

| 版本 | 安全更新支持 |
| --- | --- |
| `v1.0.x` | 支持 |
| `< 1.0.0` | 不支持 |

## 安全架构说明

Alpha·A 默认面向**个人本地或私有内网自托管**场景设计，并内置以下多层防护：

1. **凭据静态加密**：大模型 API Key、数据源 Token（如 Tushare）及外部推送渠道凭据（Webhook URL / Telegram Bot Token / SMTP 密码）均通过 `cryptography.fernet` 加密存储于 `data/app.db`，密钥来自 `APP_SECRET_KEY` 或首次自动生成的 `data/.secret_key`。REST 响应仅返回脱敏掩码，异常日志对密钥与 URL 查询参数自动遮蔽。
2. **可选访问鉴权**：配置 `APP_ACCESS_TOKEN` 后，除 `/api/health` 外的所有业务 REST 接口与 `/ws` WebSocket 握手均强制校验认证令牌。
3. **用户 Python 策略与变换隔离执行**：策略选股与回测中的 `def select(ctx)` 以及 DAG 变换节点的 Python 脚本在独立子进程中执行，启动前自动剥离敏感环境变量、限制超时与内存，并仅读取按评估日导出的只读 Parquet 切片。
4. **条件表达式 AST 白名单**：工作流条件分叉节点使用安全 AST 求值器而非 `eval()`，阻止任意代码执行。
5. **前端 XSS 防护**：所有 AI 生成的 Markdown 研报统一经由 `MarkdownRenderer` 安全渲染，禁止原始 HTML 注入与 `javascript:` 协议链接。

## 自托管安全建议

- **切勿在未设置 `APP_ACCESS_TOKEN` 的情况下直接将服务暴露至公网**；公网访问请置于带 HTTPS 与访问控制的反向代理（如 Nginx / Caddy / Tailscale）之后。
- **切勿将 `.env`、`data/.secret_key`、`data/app.db` 或 `data/market.duckdb` 提交至任何公开仓库**（已在 `.gitignore` 中默认排除）。
- 定期备份并妥善保管 `APP_SECRET_KEY`（更换密钥将导致数据库中既有加密凭据无法解密，需要重新填写）。

## 漏洞反馈

如果你发现安全漏洞（例如凭据泄露、沙箱逃逸、鉴权绕过、XSS 或依赖高危漏洞），**请勿直接在公开 Issue 中披露利用细节**。请通过以下方式私下联系维护者：

- 使用 GitHub 仓库的 **Security Advisories（私密漏洞报告）** 功能；或
- 在 GitHub 仓库联系项目维护者（提交不含敏感复现细节的联络请求）。

我们将在确认问题后尽快评估影响范围并发布修复版本。
