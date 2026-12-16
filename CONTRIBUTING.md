# 参与贡献（Contributing Guide）

感谢你对 **Alpha·A** 的关注！欢迎通过提交 Issue、完善文档、补充数据源适配器、优化前端体验或提交 Bug 修复参与共建。

## 开发环境准备

1. Fork 本仓库并克隆到本地：
   ```bash
   git clone https://github.com/<your-username>/jieke-stock-assistant.git
   cd jieke-stock-assistant
   ```
2. 后端环境（Python 3.11+，推荐 3.12）：
   ```bash
   python -m venv backend/.venv
   # Windows
   backend\.venv\Scripts\pip.exe install -e "backend[dev]"
   # macOS / Linux
   backend/.venv/bin/pip install -e "backend[dev]"
   ```
3. 前端环境（Node.js 20+）：
   ```bash
   cd frontend && npm install
   ```
4. 复制 `.env.example` 为 `.env`（如需自定义端口或访问口令）。

## 工程约束与开发约定

- **DuckDB 单写进程锁**：本地开发服务运行时，Uvicorn 持有 `data/market.duckdb` 的读写锁。请勿在后端运行期间用外部脚本直接打开正式 `data/market.duckdb`；所有 `pytest` 用例必须使用 `tmp_path` 隔离临时数据库，禁止触碰 `data/` 目录。
- **确定性优先于 LLM 幻觉**：所有技术指标、VCP/枢轴、RPS、情绪周期、估值分位、回测撮合等数值计算必须在后端用确定性算法算出后再交给 Agent 引用，不得要求大模型心算。
- **凭据与隐私安全**：
  - 严禁在代码中硬编码任何 API Key、Webhook URL、数据库文件或个人绝对路径。
  - 新增外部密钥类配置必须通过 `SecretBox`（Fernet）加密落库，API 响应必须脱敏（mask），异常日志必须遮蔽密钥。
- **前端样式与无障碍**：优先复用 `frontend/src/shared/styles/themes.css` 的语义变量（`--t-*` / `.t-card` / `.t-subtle` / `.t-badge-*`），确保 3 套主题（`graphite` / `charcoal` / `paper`）视觉一致。

## 提交前验证清单

在发起 Pull Request 前，请确保本地全部检查通过：

```bash
# 1. 后端单元测试与集成测试
backend/.venv/bin/pytest backend/tests -q

# 2. 后端 Ruff 静态检查
backend/.venv/bin/ruff check --select F backend/app backend/tests

# 3. 前端 Vitest 单元测试与 TypeScript + Vite 生产构建
cd frontend && npm test -- --run && npm run build
```

## 分支与 Commit 规范

- 请从最新 `main` 切出特性分支开发，例如 `feat/your-feature` 或 `fix/issue-summary`。
- 推荐使用 Conventional Commits 风格提交信息：
  - `feat(module): ...` — 新增功能
  - `fix(module): ...` — 修复缺陷
  - `perf(module): ...` — 性能优化
  - `docs: ...` — 文档更新
  - `test(module): ...` — 测试补充
- PR 描述请写清楚背景动机、改动要点、测试结果以及（如涉及 UI 改动）对比截图。

## 数据源与扩展点欢迎方向

- 新数据源适配器（实现 `backend/app/providers/base.py` 中的 `BaseDataProvider` 并注册到 `registry.py`）
- 炸板池/跌停池及 A 股本土 7×24 快讯备用源（详见 [docs/TODO-data-sources.md](docs/TODO-data-sources.md)）
- 更多确定性短线研究工具（遵循 `BaseToolProvider` / `ToolSpec` 契约）
- 量化选股因子扩展与前端可视化增强
