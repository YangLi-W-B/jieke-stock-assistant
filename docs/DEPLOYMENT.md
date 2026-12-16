# 部署、历史回填与运维手册（Deployment & Operations）

本文档涵盖 Alpha·A 的容器化部署、本地开发、环境变量配置、全市场历史数据并发回填、多源路由切换与常见问题排查。

---

## 1. Docker Compose 一键部署（推荐）

需预先安装 Docker Engine 与 Docker Compose v2。

```bash
# 1. 复制环境变量模板并按需修改（公网/共享内网务必设置 APP_ACCESS_TOKEN）
cp .env.example .env

# 2. 构建并后台启动（前后端双容器）
docker compose up -d --build

# 可选：同时预装 BaoStock + AkShare 历史日线与补充数据源插件
INSTALL_PROVIDERS=true docker compose up -d --build

# 3. 检查容器健康状态与实时日志
docker compose ps
docker compose logs -f backend

# 4. 停止服务（宿主机 ./data 持久化数据不会丢失）
docker compose down
```

- 默认访问地址：`http://127.0.0.1:5173`（Nginx 托管前端静态资源并反向代理 `/api/` 与 `/ws`）。
- 宿主机 `./data` 挂载到容器内 `/app/data`，保存 `app.db`、`market.duckdb` 与 `.secret_key`。
- 如需升级后端可选插件依赖并热重建：
  ```bash
  INSTALL_PROVIDERS=true docker compose build backend
  docker compose up -d --no-deps backend
  ```

---

## 2. 本地开发环境部署

### Windows（PowerShell 5.1 / 7+）

```powershell
# 1. 后端虚拟环境与依赖（Python 3.11+，推荐 3.12）
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\pip.exe install -e "backend[dev]"

# 可选：安装 BaoStock + AkShare（锁定 akshare==1.20.77）
backend\.venv\Scripts\pip.exe install -e "backend[providers]"

# 2. 前端依赖（Node.js 20 LTS+，建议使用 npm.cmd 规避执行策略限制）
Set-Location frontend
npm.cmd install
Set-Location ..

# 3. 一键启动前后端热重载服务（Ctrl+C 自动完整终止进程树并释放 DuckDB 锁）
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1
```

### macOS / Linux

```bash
python3 -m venv backend/.venv
backend/.venv/bin/pip install -e "backend[dev]"
# 可选：backend/.venv/bin/pip install -e "backend[providers]"

(cd frontend && npm install)

# 终端 1：后端
(cd backend && ./.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload)
# 终端 2：前端
(cd frontend && npm run dev -- --host 127.0.0.1 --port 5173)
```

---

## 3. 环境变量全表（`APP_` 前缀）

后端通过根目录 `.env`（Docker）、`backend/.env`（本地）或系统环境变量读取配置（详见 [`.env.example`](../.env.example)）：

| 变量名 | 默认值 | 说明 |
| --- | --- | --- |
| `APP_HOST` | `127.0.0.1` | 后端监听地址（Docker 容器内自动设为 `0.0.0.0`） |
| `APP_PORT` | `8000` | 后端监听端口 |
| `APP_DATA_DIR` | `./data` | 本地运行时数据目录（不入库） |
| `APP_SECRET_KEY` | 自动生成 | 加密数据源 Token、大模型 API Key、通知凭据的 Fernet 密钥（留空自动生成至 `data/.secret_key`） |
| `APP_ACCESS_TOKEN` | 无 | 可选全局访问口令；启用后所有业务 REST 接口与 `/ws` 握手均须认证 |
| `APP_ENABLE_POLLER` | `true` | 是否启用盘中交易时段行情轮询与异动检测 |
| `APP_ENABLE_SCHEDULER` | `true` | 是否启用 A 股交易日历感知定时调度引擎 |
| `APP_INTRADAY_QUOTE_INTERVAL_SECONDS` | `3` | 盘中可见页/自选股快通道报价轮询间隔（秒） |
| `APP_INTRADAY_FULL_SNAPSHOT_INTERVAL_SECONDS` | `10` | 盘中全 A 股票列表快照主动刷新间隔（秒，休市自动降频） |
| `APP_INTRADAY_OVERVIEW_INTERVAL_SECONDS` | `15` | 盘中大盘概览轮询间隔（秒） |
| `APP_PROVIDER_COOLDOWN_SECONDS` | `60` | 数据源单能力异常熔断冷却时长（秒） |

---

## 4. 全市场历史数据并发回填（`scripts/backfill.cmd`）

本地策略选股、RPS 相对强度排行、VCP 形态分析与多年期历史回测依赖 DuckDB 中沉淀的日线、财报、估值与板块历史数据。可在 Web 端 **系统设置 → 数据同步与回填** 触发，或在后端在线时通过命令行并发回填：

> 若启用了 `APP_ACCESS_TOKEN`，运行脚本前请在当前终端先设置同名环境变量。

```powershell
# 1. 回填全市场前复权日线（默认 6 路并发，近 3 年，支持断点续传）
.\scripts\backfill.cmd
.\scripts\backfill.cmd --status                    # 查询日线回填进度
.\scripts\backfill.cmd --wait                      # 跟踪运行中的任务（空闲时自动启动）
.\scripts\backfill.cmd --cancel                    # 当前批次完成后安全停止并保存断点
.\scripts\backfill.cmd --workers 4 --limit 100     # 限制并发数与单批标的数量

# 2. 回填财报、历史估值、行业与概念指数（可与日线回填并行）
.\scripts\backfill.cmd --extra --workers 2
.\scripts\backfill.cmd --extra --status            # 查看附加四项进度
.\scripts\backfill.cmd --extra --cancel            # 停止附加任务并保留断点
```

回填行为说明：
- 并发范围 `1–8`；关闭终端不会中断后端正在运行的回填任务。
- 每批写入 DuckDB 后自动保存断点，重跑会自动跳过同一时间窗口已达标的股票。
- 同花顺行业/概念与东财行业/概念分类口径不同，分源保存不强行合并，前端大盘板块热力展示时会自动按 `(sector_type, name)` 去重优先展示信息更完整的条目。

---

## 5. A 股多源路由与免重启回滚

默认免费多源优先级（可在 **系统设置 → 数据源插件** 拖拽调整，下一次请求立即生效）：

- **实时行情**：腾讯批量直连（300 只/批）→ 新浪并发热备（漏码定向补拉）→ 东财
- **日线与分时**：AKShare 腾讯前复权 / 腾讯直连 → 新浪备用 → 本地 DuckDB 归档
- **沪深北名录与财报估值**：交易所名录 + 新浪财报（含公告日）+ 东财历史估值
- **行业/概念板块与资金流**：同花顺（`ths`）→ 东财备用（东财直连与 AKShare 封装共享上游族冷却）
- **公告与龙虎榜**：个股公告由巨潮（`cninfo`）独立路由；龙虎榜支持按需及盘后冷却防抖补齐前排席位

免重启切换与回滚步骤：
1. 调整前调用 `GET /api/providers` 备份当前 `priorities` 与各源禁用状态。
2. 在页面拖拽或调用 `PUT /api/providers/priorities/{capability}`（请求体 `{"ordered_provider_ids": [...]}`）即时切换。
3. 异常时将备份的 `ordered_provider_ids` 写回即可零重启回滚，历史数据继续由本地 DuckDB 归档承接。

---

## 6. 外部告警推送渠道配置

在 **系统设置 → 消息通知渠道** 中配置（全部密钥与 Webhook 经 Fernet 加密存储，支持一键测试推送）：

- **企业微信 / 钉钉 / 飞书 / 通用 Webhook**：填写机器人 Webhook URL（可选填写加签 Secret）。
- **Telegram Bot**：填写 `bot_token` 与 `chat_id`（群组通常以 `-100` 开头）。
- **Email SMTP**：填写 `smtp_host`、`smtp_port`（`465` 自动启用 SSL，其他端口自动 `STARTTLS`）、`smtp_user`、`smtp_pass` 与 `smtp_to`（多个收件人可用逗号或分号分隔）。

---

## 7. 常见问题排查

### Q1：启动或脚本报错 `Cannot open file ".../data/market.duckdb": 另一个程序正在使用此文件`
- **原因**：DuckDB 同一时间仅允许单个读写进程持有锁，通常是因为后台已有正在运行的 Uvicorn/Python 后端进程（或上次异常退出的子进程）。
- **解决**：
  - 使用 `.\scripts\dev.ps1` 启动并在退出时按 `Ctrl+C` 自动清理整个进程树；
  - 若残留旧进程，按报错提示中的 PID 关闭旧后端进程后再启动；
  - 请勿在后端在线时用外部 Python 脚本直接打开 `data/market.duckdb`。

### Q2：AI 功能提示「尚未配置已启用的大模型供应商」
- **解决**：前往 **系统设置 → 大模型网关**，添加任意支持的供应商（如 DeepSeek、OpenAI、Anthropic Claude、Google Gemini 或本地 Ollama），点击「连通性测试」确认 TTFT 正常后保存启用即可。

### Q3：闭市后打开大盘或板块出现短暂降级提示
- **原因**：部分免费上游在闭市/夜间存在限流或维护（如东财 502 / 延迟跳转）。
- **说明**：系统会自动降级读取本地 DuckDB 归档及 SQLite `last_indices_snapshot` 持久化指数快照；待次日开盘或执行一次有效同步归档后会自动恢复毫秒级响应。
