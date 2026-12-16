# Changelog

All notable changes to **Alpha·A (`jieke-stock-assistant`)** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-16

首个面向社区发布的完整开源版本，打通数据中台、盘面驾驶舱、短线流派多 Agent 会诊、量化选股与高仿真回测、可视化 DAG 工作流、交易日历定时调度与 Docker Compose 容器化部署全闭环。

### Added

- **多源 A 股数据中台与盘面驾驶舱（Phase 1）**
  - 插件化数据源路由 `DataRouter`：接入腾讯、新浪、同花顺、巨潮资讯、东方财富、BaoStock、AkShare 与 Tushare，支持按能力调整优先级、服务族级熔断冷却、TTL 缓存、Singleflight 单飞合并、HTTP 连接池与闭市终态本地归档（`15:05` 行情 / `17:35` 龙虎榜）。
  - 双存储架构：SQLite 负责配置/会话/工作流及 Fernet 对称加密凭据，DuckDB + Polars 负责本地历史日线、财报、估值分位、板块与龙虎榜数仓。
  - 大盘紧凑/舒展双布局驾驶舱、6 大核心指数收盘持久化兜底、概念/行业板块热力图（按名去重）与 5 日轮动矩阵、连板梯队三池状态、全 A 5,500+ 服务端分页列表与 5 页签个股深度研究抽屉。
  - 3 套低眩光护眼主题（暗夜石墨 / 暖炭护眼 / 雾白纸感）与全局 `Ctrl+K` 命令面板。
- **龙虎榜、异动引擎与多源大模型对话（Phase 2）**
  - 龙虎榜每日明细、机构与知名游资自动打标、营业部反查与上榜后 1/3/5 日真实溢价统计、后台冷却防抖席位补齐。
  - 盘中异动监控规则引擎与一键 AI 归因。
  - 统一多源 LLM 网关：支持 OpenAI 兼容端点、Anthropic Claude（Prompt Cache Breakpoints）与 Google Gemini，支持场景级路由故障切换、TTFT 探针、调用审计、三层缓存友好 Prompt 与双水位滞后上下文压缩。
- **短线实战专业 Agent 工作室与多风格并行会诊**
  - 扩展至 **25 个确定性只读 A 股投研工具**，新增：VCP 波动收缩与关键枢轴风报比、全市场 RPS 相对强度与二阶段趋势模板、板块龙头与姐妹股同步确认、短线情绪周期与连板晋级率、历史估值分位与公告排雷体检、一调多合个股短线全景快照及批量个股对比。
  - 升级 **10 位预置投研专家**（1 位投研总管 + 3 位经典著作短线交易流派 `@利弗莫尔` / `@VCP突破` / `@龙头接力` + 6 位专职研究员），支持安全官方模板同步与保留模型绑定的模板重置。
  - 新增 `MultiStylePanelService`（`POST /api/ai/panel-analysis`）：1 次确定性预取共享事实包 → 2–4 个流派并行独立推演 → 投研主编综合裁决与一票否决，并集成至 Agent 工作室、AI 对话、悬浮副驾与个股研究抽屉；支持快捷流派切换与实时流式中止。
- **无状态策略选股与 A 股高仿真回测（Phase 3）**
  - 三阶选股中心：内置 6 大预设模板、可视化 AND/OR 规则编辑器、AI 自然语言转译（人工审核不自动执行）、独立子进程 `def select(ctx)` Python 策略与版本管理、`live_only` 防前视校验及 `full_market_max_date` 防单股日期偏斜。
  - A 股真实规则回测引擎：Parquet 切片隔离、严格 T+1、创业板 `2020-08-24` / 科创板 / 北交所 / ST / 新股前 5 日差异化涨跌幅、涨停拒买 / 跌停顺延、佣金/印花税/滑点、止盈止损与均线择时、WS 实时进度与取消、多回测并排对比及成交表分页。
- **可视化 DAG 工作流、交易日历定时调度与容器化部署（Phase 4）**
  - React Flow 7 节点可视化工作流画布、Kahn 拓扑防环与同层并发、多空多轮辩论共享上游不可变快照、AST 安全条件分叉、研报自动归档与写入自选池（内置 3 套模板）。
  - A 股交易日历感知定时调度器（自动识别周末与法定节假日、7 套预置作业、失败重试与每日选股快照）。
  - 全渠道加密通知推送（企业微信 / 钉钉 / 飞书 / 通用 Webhook / Telegram Bot / Email SMTP）。
  - Docker Compose 一键部署配置、Nginx WebSocket 反向代理及 Windows `scripts/dev.ps1` / `scripts/backfill.cmd` 工具脚本。

### Fixed & Hardened (Pre-Release QA)

- 针对深度研判/思考模型将默认 `max_tokens` 提升至 `8192`，新增思考耗尽空输出收敛续写与明确错误回传，前端展示截断告警徽章。
- 修复 `_compute_fund_flow_20d` 在部分历史日线缺失 `amount` 时导致 20 日 VWAP 失真的问题，引入成对覆盖校验、手/股 100 倍量纲修正与成交量加权典型价兜底。
- 修复单个标的提前拉取最新日线导致 `/screener` 全市场默认评估日偏斜为单股扫描的问题。
- 为 `HistoryJob.fetch` 透传批量离线 `per_attempt_timeout`（`60s` / `360s`），避免离线回填命中短超时。
- 修复 `llm_gateway.py` 与 `sqlite.py` 潜在循环导入；补齐全站 K 线边距、实时工具轨迹展示、空状态流派联动、抽屉 `Escape` 关闭与无障碍标注。
