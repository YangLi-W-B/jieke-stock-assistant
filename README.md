# Alpha·A — A 股 AI 投研工作台 (`jieke-stock-assistant`)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/badge/Release-v1.1.0-brightgreen.svg)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](backend/pyproject.toml)
[![React](https://img.shields.io/badge/React-19%20%2B%20TypeScript-61DAFB.svg)](frontend/package.json)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg)](backend/pyproject.toml)
[![DuckDB](https://img.shields.io/badge/DuckDB%20%2B%20Polars-Local%20Warehouse-FFF000.svg)](docs/ARCHITECTURE.md)

**Alpha·A** 是一款面向个人交易者与投研爱好者的**自托管 A 股全链路 AI 投研工作台**。采用前后端分离架构（FastAPI + SQLite + DuckDB + Polars 后端，React 19 + TypeScript + Vite + ECharts + React Flow 前端），将**盘面驾驶舱与异动盯盘**、**K 线时光机（历史分身与盲测复盘）**、**龙虎榜与游资席位画像**、**经典交易著作短线流派 Agent 与多风格并行会诊**、**无状态策略选股与 A 股高仿真回测**、**可视化 DAG 投研工作流**及**交易日历感知定时调度**整合为一套本地可控的闭环系统。

> **免责声明（Disclaimer）**  
> 本项目仅用于个人金融数据工程学习、量化策略回测验证与 AI 辅助研究，**不构成任何投资建议、收益承诺或证券交易依据**。A 股市场存在显著波动与政策风险，所有基于本系统生成的研报、作战卡、选股结果或回测绩效均须由使用者自行独立核验并承担全部交易盈亏。

---

## 界面预览

### 1. A 股盘面驾驶舱（4-Tab 机构级架构 · 6 大核心指数 · AI 脉搏与主力资金动向 · 板块热力）
![A 股盘面驾驶舱](docs/screenshots/market-overview.png)

### 2. K 线时光机（0-Token 历史相似分身检索 · 概率扇形图 · 零前视盲测复盘）
![K 线时光机](docs/screenshots/timemachine.png)

### 3. Agent 工作室（`1 + 3 + 6` 预置专家编组 · 经典交易著作流派 · 25 个确定性工具）
![Agent 工作室](docs/screenshots/agent-studio.png)

### 4. 个股深度研究工作台（前复权 K 线 + 5 页签财务/筹码/龙虎榜/AI 研报 · 一键找历史分身）
![个股深度研究工作台](docs/screenshots/stock-workbench.png)

### 5. 单快照多风格并行会诊与投委会「短线作战卡」
![多风格并行会诊作战卡](docs/screenshots/multi-style-panel.png)

### 6. React Flow 可视化 DAG 投研工作流画布（多空辩论 + 条件分叉 + 研报归档）
![可视化 DAG 投研工作流](docs/screenshots/workflow-canvas.png)

---

## 核心特性一览

| 模块 | 核心能力 |
| --- | --- |
| **盘面驾驶舱与多源数据中台** | 插件化防封控多源路由（腾讯 / 新浪 / 同花顺 / 巨潮 / BaoStock / AkShare / Tushare），支持单能力优先级动态调整、上游服务族熔断冷却、TTL 缓存 + 单飞合并（Singleflight）与闭市终态本地归档；**4-Tab 机构级盘面驾驶舱**（盘面总览 / 全量板块 / 完整轮动矩阵 / 资金与 44 只核心 ETF 看板，含 6 大核心指数持久化兜底、全市场涨跌分布、AI 脉搏与主力资金动向、连板梯队、自选股实时订阅与盘中异动归因）；全 A 5,500+ 股票服务端分页列表与支持 ETF 专属适配的个股深度研究抽屉；3 套低眩光护眼主题与全局 `Ctrl+K` 命令面板 |
| **K 线时光机（历史分身与盲测）** | 0-Token 本地多特征相似形态检索引擎（支持同题材 / 同行业 / 同自选 / 全市场 / 自身历史，基于 DuckDB 列式加载与向量化打分，输出 Top-K 历史分身、未来 5/10/20 日胜率、盈亏比、最大回撤与概率扇形图）；**零前视盲测推演训练场**（匿名化经典行情、巨潮公告日期脱敏防剧透、三向决策评分与按需低 Token 流派 AI 教官复盘）；复盘笔记、盲测胜率排行与 Markdown 一键导出 |
| **短线实战 Agent 工作室与多风格并行会诊** | 内置 **10 位预置投研专家**（1 位投研总管 + **3 位经典交易著作短线流派**：`@利弗莫尔` 关键点趋势、`@VCP突破` 欧奈尔/米勒维尼二阶段突破、`@龙头接力` A 股情绪接力 + 6 位专职研究员）与 **25 个确定性只读 A 股投研工具**（含 VCP 形态与枢轴止损、全市场 RPS、板块龙头与姐妹股共振、短线情绪周期与晋级率、估值分位与公告排雷、一调多合全景快照）；支持**单快照多风格并行会诊**（1 次预取共享事实包 → 2–4 流派并行独立推演 → 投研主编一票否决终审作战卡）、对话/悬浮副驾/个股抽屉快捷流派切换、思考模型 `8192` Token 预算与空输出兜底恢复、以及安全的官方模板同步/重置 |
| **龙虎榜与盘中异动监控** | 每日龙虎榜明细与榜单日期/席位覆盖标注、机构专用与知名游资席位自动打标（支持自定义规则）、席位反查与上榜后 1/3/5 日真实溢价统计、后台冷却防抖席位补齐；盘中异动规则监控引擎与一键 AI 归因 |
| **无状态策略选股与 A 股高仿真回测** | 三阶选股中心（内置策略模板、可视化 AND/OR 规则编排、AI 自然语言转译与人工审核确认、独立隔离子进程 `def select(ctx)` Python 策略与版本管理、`full_market_max_date` 防单股日期偏斜、`live_only` 严格防前视）；A 股真实规则回测中心（Parquet 切片隔离、严格 T+1、创业板 `2020-08-24` / 科创板 / 北交所 / ST / 新股前 5 日差异化涨跌幅、涨停拒买 / 跌停顺延、佣金/印花税/滑点、止盈止损与大盘均线择时、WS 实时进度取消、多回测对比与 30 条分页成交明细） |
| **可视化 DAG 工作流与交易日历定时** | React Flow 可视化投研编排画布（7 类节点、Kahn 拓扑防环与同层并发、多空多轮辩论共享不可变快照、AST 安全条件分叉、子进程 Python 变换、研报自动归档与写入自选池，内置盘前早报 / 盘后复盘 / 选股多空辩论 3 套模板）；A 股交易日历感知调度器（自动识别周末与法定节假日、7 套预置作业、失败重试与日志）；全渠道 Fernet 加密告警推送（企微 / 钉钉 / 飞书 / Webhook / Telegram Bot / Email SMTP） |
| **多源大模型网关与缓存优化** | 统一接入 OpenAI 兼容端点（DeepSeek / Kimi / Qwen / GLM / SiliconFlow / Ollama 等）、Anthropic Claude（自动注入 Prompt Cache Breakpoints）与 Google Gemini；按场景路由与自动故障切换、TTFT 连通性探针、三层缓存友好 Prompt 结构与双水位滞后上下文压缩 |

---

## 快速开始

提供 **Docker Compose 一键部署**（推荐自托管）与 **本地开发启动**（Windows / macOS / Linux）两种方式。

### 方式一：Docker Compose 一键部署（推荐）

需已安装 Docker Engine 与 Docker Compose v2：

```bash
# 1. 克隆仓库并准备环境变量模板（可选修改端口或访问口令）
git clone https://github.com/YangLi-W-B/jieke-stock-assistant.git
cd jieke-stock-assistant
cp .env.example .env

# 2. 构建并后台启动前后端服务
docker compose up -d --build

# 可选：同时预装 BaoStock / AkShare 历史日线与补充数据源插件
INSTALL_PROVIDERS=true docker compose up -d --build

# 3. 查看运行状态与日志
docker compose ps
docker compose logs -f backend
```

- 启动完成后访问：`http://127.0.0.1:5173`
- 持久化数据统一存放在宿主机 `./data`（含 `app.db`、`market.duckdb` 与 `.secret_key`），升级镜像不丢失配置与历史库。
- 首次进入后建议前往 **系统设置 → 大模型网关** 配置你的 LLM Provider（如 DeepSeek / OpenAI / Claude / Gemini / 本地 Ollama），即可启用 AI 对话、个股研报与多风格并行会诊。

### 方式二：本地开发环境

#### 环境要求
- **Python**：`3.11+`（推荐 `3.12`）
- **Node.js**：`20 LTS+`

#### Windows PowerShell

```powershell
# 1. 初始化后端虚拟环境
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\pip.exe install -e "backend[dev]"
# 可选：安装 BaoStock + AkShare 历史数据插件
backend\.venv\Scripts\pip.exe install -e "backend[providers]"

# 2. 安装前端依赖
Set-Location frontend
npm.cmd install
Set-Location ..

# 3. 一键启动前后端开发服务（Ctrl+C 自动清理进程树释放 DuckDB 锁）
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1
```

#### macOS / Linux

```bash
# 1. 初始化后端虚拟环境
python3 -m venv backend/.venv
backend/.venv/bin/pip install -e "backend[dev]"
# 可选：backend/.venv/bin/pip install -e "backend[providers]"

# 2. 安装前端依赖
(cd frontend && npm install)

# 3. 分别启动后端与前端
(cd backend && ./.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload)
(cd frontend && npm run dev -- --host 127.0.0.1 --port 5173)
```

更多运维细节（环境变量全表、历史日线/财报/估值并发回填、多源切换与免重启回滚、推送渠道配置及常见问题排查）请查阅 [部署与运维手册](docs/DEPLOYMENT.md)。

---

## 进阶文档导航

| 文档 | 内容说明 |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 系统分层架构、SQLite + DuckDB 双存储设计、DataRouter 缓存与熔断、LLM Prompt Cache 与隔离回测原理 |
| [docs/AGENT_STYLES.md](docs/AGENT_STYLES.md) | 10 位预置投研专家、三大经典交易著作短线流派、25 个确定性工具全景清单与多风格并行会诊工作机制 |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Docker 部署、本地开发、全市场历史数据并发回填（`scripts/backfill.cmd`）、多源故障切换与排错指南 |
| [docs/TODO-data-sources.md](docs/TODO-data-sources.md) | A 股免费数据源稳定性治理记录与后续 Roadmap |
| [CHANGELOG.md](CHANGELOG.md) | 版本发布日志（当前 `v1.1.0`） |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 贡献指南、开发规范与测试验证流程 |
| [SECURITY.md](SECURITY.md) | 本地自托管安全模型、凭据加密机制与漏洞反馈说明 |

---

## 测试与质量验证

```bash
# 后端全量测试（141 项用例，全部基于 tmp_path 隔离，不触碰线上 data/ 库）
backend/.venv/bin/pytest backend/tests -q          # macOS / Linux
backend\.venv\Scripts\pytest.exe backend\tests -q  # Windows

# 后端静态检查
backend\.venv\Scripts\ruff.exe check --select F backend\app backend\tests

# 前端全量单元测试（21 个测试文件 / 53 项用例）与生产构建
cd frontend && npm test -- --run && npm run build
```

---

## 项目目录结构

```text
jieke-stock-assistant/
├── backend/
│   ├── Dockerfile                 # Python 3.12 精简镜像与健康检查
│   ├── pyproject.toml             # 后端依赖、可选 providers 插件及 pytest/ruff 配置
│   ├── app/
│   │   ├── ai/                    # 多源 LLM 网关、25 确定性投研工具、10 预置专家、多风格会诊、上下文压缩
│   │   ├── api/                   # FastAPI REST 路由、鉴权守卫与 /ws WebSocket Hub
│   │   ├── core/                  # Settings 配置、Fernet 加密、A 股交易日历与涨跌幅规则
│   │   ├── domain/                # 统一规范化 A 股领域模型
│   │   ├── market/                # 大盘聚合、龙虎榜、异动引擎、全渠道通知、历史并发回填
│   │   ├── providers/             # 插件化数据源适配器（腾讯/新浪/同花顺/巨潮/东财/BaoStock/AkShare/Tushare）与路由熔断
│   │   ├── quant/                 # Polars 无状态选股、防前视校验、Parquet 切片与独立子进程回测引擎
│   │   ├── scheduler/             # A 股交易日历感知定时调度中心与每日选股快照
│   │   ├── storage/               # SQLite（配置/会话/工作流/加密凭据）+ DuckDB（行情/财报/估值/龙虎榜数仓）
│   │   ├── timemachine/           # K 线时光机（0-Token 多特征历史分身引擎、零前视盲测与复盘笔记）
│   │   └── workflow/              # DAG 拓扑校验、异步并发执行器、多空辩论与内置模板
│   └── tests/                     # 后端单元、集成与端到端测试套件
├── frontend/
│   ├── Dockerfile                 # Node 22 构建 + Nginx 1.27 静态托管镜像
│   ├── nginx.conf                 # SPA 路由回退 + /api/ 与 /ws 反向代理
│   └── src/
│       ├── app/                   # AppShell、三套护眼主题、全局 Ctrl+K 命令面板
│       ├── features/              # 驾驶舱、股票、龙虎榜、选股、回测、K 线时光机、对话、Agent、工作流、定时、设置
│       └── shared/                # API/WS 客户端、领域类型、XSS 安全 MarkdownRenderer 与通用组件
├── docs/                          # 面向社区的架构、流派 Agent、部署运维与数据源治理文档
├── scripts/
│   ├── dev.ps1                    # Windows 一键启动前后端并安全清理进程树脚本
│   └── backfill.cmd               # 全市场历史日线/财报/估值/板块并发断点续传回填工具
├── docker-compose.yml             # Docker Compose 一键编排
├── .env.example                   # 环境变量配置模板
├── CHANGELOG.md                   # 版本变更记录
├── CONTRIBUTING.md                # 贡献指南
├── SECURITY.md                    # 安全策略
└── LICENSE                        # MIT 开源协议
```

---

## 参与贡献与协议

欢迎提交 Issue、Feature Request 或 Pull Request，详情请参考 [CONTRIBUTING.md](CONTRIBUTING.md)。  
本项目采用 [MIT License](LICENSE) 开源。
