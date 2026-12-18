# 系统架构与工程设计（Architecture）

Alpha·A 采用**本地自托管、前后端分离、双存储协同、确定性计算与 AI 编排解耦**的架构设计，兼顾盘中低延迟盯盘、全市场批量量化计算与多源大模型低成本稳定调用。

---

## 1. 总体架构图

```mermaid
flowchart TB
    subgraph Client["前端 SPA（React 19 + TypeScript + Vite + ECharts + React Flow）"]
        UI["11 大功能页面 + 个股/ETF 研究抽屉 + 悬浮副驾 + 多风格会诊弹窗"]
        Store["TanStack Query + Zustand + WebSocket Client"]
    end

    Proxy["Nginx（生产）/ Vite Proxy（开发）<br/>REST /api/* & WS /ws"]

    subgraph Backend["后端服务（FastAPI + Uvicorn Async）"]
        API["REST Routers + Access Token Guard + WebSocket Hub"]
        Market["行情聚合 MarketAggregator<br/>全A快照 StockListService<br/>龙虎榜 LhbService · 异动 AnomalyEngine"]
        AI["LlmGateway（多源/Prompt Cache）<br/>AgentRunner（ReAct 护栏）<br/>MultiStylePanelService（3阶段并发会诊）<br/>25 只读确定性投研工具"]
        Quant["ScreenerService（Polars 选股）<br/>BacktestService（A股规则回测）<br/>TimeMachine（0-Token 历史分身 & 盲测）<br/>SubprocessRunner（隔离进程执行）"]
        Flow["WorkflowEngine（Kahn DAG 并发）<br/>TradingCalendarScheduler（交易日历定时）<br/>Notifier（全渠道加密推送）"]
    end

    subgraph DataLayer["数据源与双存储引擎"]
        Router["DataRouter<br/>能力优先级 · 上游族熔断 · TTL/Singleflight"]
        SQLite[("SQLite (data/app.db)<br/>配置 / 会话 / 工作流 / Fernet 加密凭据")]
        DuckDB[("DuckDB (data/market.duckdb)<br/>全A日线 / 财报 / 估值 / 板块 / 龙虎榜 / 涨跌停")]
        LLM["外部或本地大模型<br/>OpenAI 兼容 / Anthropic / Gemini / Ollama"]
        Feeds["多源行情接口<br/>腾讯 / 新浪 / 同花顺 / 巨潮 / 东财 / BaoStock / AkShare / Tushare"]
    end

    UI <--> Store <--> Proxy <--> API
    API --> Market & AI & Quant & Flow
    Market --> Router & DuckDB & SQLite
    AI --> LLM & Market & DuckDB & SQLite
    Quant --> DuckDB & SQLite
    Flow --> Market & AI & Quant & SQLite
    Router --> Feeds
```

---

## 2. 双存储协同设计（SQLite + DuckDB）

为避免分析型全市场扫描阻塞高频配置/会话读写，系统按工作负载拆分两座嵌入式数据库（均持久化在 `data/`）：

| 数据库 | 定位 | 存储内容 | 并发策略 |
| --- | --- | --- | --- |
| **SQLite** (`data/app.db`) | 事务型业务库（SQLAlchemy Async + `aiosqlite`） | 数据源优先级、Fernet 加密 API Key / Webhook、Agent 模板与运行记录、多会话对话历史、工具产物卸载表、选股策略与版本、回测任务元数据、时光机盲测记录与复盘笔记、DAG 工作流与研报归档、定时作业与归档终态标记（`sync_states`） | 异步短事务，低锁竞争 |
| **DuckDB** (`data/market.duckdb`) | 列式分析数仓（`duckdb` + `polars`） | 5,500+ 只 A 股证券主表、数百万条前复权日线、季报/年报与营收构成、历史 PE/PB 估值快照、概念/行业板块日线与轮动、涨跌停三池归档、龙虎榜与席位明细、快讯与公告 | 应用内单连接 + 异步写锁串行写入 + `asyncio.to_thread` 并发只读游标 |

> **工程说明**：DuckDB 文件同一时刻只允许一个读写进程打开；本地运行时由 FastAPI 进程独占，所有后台任务与并发回填均通过应用内 `DuckDBWarehouse` 共享连接写入。

---

## 3. DataRouter 防封控与低延迟治理

A 股免费公开接口普遍存在盘中限频、盘后 302 跳转或偶发 502 问题。`backend/app/providers/router.py` 封装了统一容错层：

1. **按能力（Capability）独立优先级路由**：如实时报价默认 `腾讯 → 新浪 → 东财`，行业板块默认 `同花顺 → 东财`，公告独立路由至 `巨潮（cninfo）`，可在 Web 端随时拖拽生效、免重启回滚。
2. **上游服务族共享熔断（Upstream Family Cooldown）**：同一上游（如东财直连与其 AKShare 封装）共享冷却状态，避免重复击穿同一超时节点。
3. **TTL 缓存 + 单飞合并（Singleflight Coalescing）**：同一 `cache_key` 的并发请求仅向外部发出 1 次网络调用，其余协程复用同一 Future，配合长连接 HTTP Pool 大幅削减盘中并发耗时。
4. **单次尝试快超时与批量分层**：交互请求采用短单源超时（4–5s）快速切备用源；后台大批量回填（`HistoryJob`）显式透传 `60s / 360s` 离线超时，互不干扰。
5. **闭市终态归档（Post-Close Archive Finality）**：行情/板块/资金流/涨跌停在 `15:05` 后、龙虎榜在 `17:35` 后写入完整归档并打标，后续查询直接毫秒级命中本地 DuckDB；6 大核心指数同步持久化至 SQLite `last_indices_snapshot`，闭市外网异常时降级展示最近收盘指数而非空白。

---

## 4. 确定性计算与 AI 工程护栏

为消除大模型在股票价格、技术指标和风控计算上的“心算幻觉”与成本失控，AI 层遵循以下工程原则：

- **确定性前置计算**：均线、MACD/KDJ/RSI/布林带、ATR14、20 日 VWAP（带缺失成交额校验与手/股 100 倍量纲修正）、第二阶段趋势模板、VCP 收缩序列、全市场 RPS、短线情绪周期晋级率与公告关键词排雷，全部由 Python/DuckDB 确定性算法算出并附带 `as_of` 日期与降级标记。
- **三层缓存友好 Prompt 结构**：
  - Layer 1（静态前缀）：角色边界 + A 股分析标尺 + 工具纪律 + 证伪铁律 + 输出契约 + 字典序固定工具 Schema（确保 OpenAI/DeepSeek/Anthropic Prompt Cache 字节级命中）。
  - Layer 2（锚点与共享事实快照）：压缩锚点或单次预取的不可变事实包。
  - Layer 3（动态尾段）：当前交易时段上下文 + 最近对话轮次。
- **反失控 ReAct 状态机（`AgentRunner`）**：最大步数硬上限 + 强制收敛终步（`tool_choice_none=True`）、参数归一化同参重复调用拦截、单工具超时熔断、大工具结果卸载为 Artifact、WebSocket/REST 双向实时中止。
- **思考模型截断防护**：深度研判场景默认 `max_tokens=8192`；当思考模型在 `reasoning_content` 耗尽上限导致正文为空时自动触发一次精炼收敛续写，若仍为空明确返回错误而非静默空卡，前端透传显示 `truncated` 告警。

---

## 5. 量化选股、回测隔离与防前视机制

- **全市场日期防偏斜**：`DuckDBWarehouse.get_coverage_stats()` 计算全市场覆盖达标的 `full_market_max_date`，防止浏览单只个股提前写入新日线导致全市场选股仅扫描 1 只标的。
- **严格防未来函数校验**：引用仅含当日实时快照的字段时自动标记 `live_only=True`，禁止进入历史回测引擎。
- **独立子进程隔离**：策略选股与回测中的自定义 Python 脚本（`def select(ctx)`）均在按 `end_date` 导出的只读 Parquet 切片目录上、由剥离敏感环境变量的独立子进程运行，受超时与内存上限保护。
- **A 股真实撮合规则**：严格 T+1、主板 10% / 创业板（`2020-08-24` 前后自动切换 10%/20%）/ 科创板 20% / 北交所 30% / ST 5% / 新股前 5 日无涨跌幅限制、涨停拒买与跌停顺延、佣金/最低 5 元/过户费/印花税与滑点建模。
