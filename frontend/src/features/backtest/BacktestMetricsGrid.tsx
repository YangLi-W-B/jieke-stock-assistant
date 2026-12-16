import React from "react";
import { AlertCircle } from "lucide-react";
import { formatPct } from "../../shared/api/client";
import type { BacktestRunRecord } from "../../shared/types/domain";

interface Props {
  run: BacktestRunRecord;
}

export const BacktestMetricsGrid: React.FC<Props> = ({ run }) => {
  const m = run.metrics;
  const retCls = m.total_return_pct > 0 ? "t-up" : m.total_return_pct < 0 ? "t-down" : "t-strong";
  const alphaCls = m.excess_alpha_pct > 0 ? "t-up" : m.excess_alpha_pct < 0 ? "t-down" : "t-muted";

  return (
    <div className="space-y-2">
      {run.benchmark_is_synthetic && (
        <div className="t-badge-warn rounded-lg px-3 py-1.5 text-xs flex items-center gap-1.5">
          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
          <span>
            本地数据仓暂未同步 {run.config.benchmark_code} 历史指数日线，已自动采用全样本等权指数作为对比基准。
          </span>
        </div>
      )}

      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2.5">
        <div className="t-card p-3">
          <div className="text-[11px] t-muted">策略总收益</div>
          <div className={`text-lg font-semibold mono mt-0.5 ${retCls}`}>{formatPct(m.total_return_pct)}</div>
          <div className="text-[11px] t-muted mono mt-0.5">基准 {formatPct(m.benchmark_return_pct)}</div>
        </div>

        <div className="t-card p-3">
          <div className="text-[11px] t-muted">年化收益 / Alpha</div>
          <div className="text-lg font-semibold mono mt-0.5 t-strong">{formatPct(m.annual_return_pct)}</div>
          <div className={`text-[11px] mono mt-0.5 ${alphaCls}`}>超额 {formatPct(m.excess_alpha_pct)}</div>
        </div>

        <div className="t-card p-3">
          <div className="text-[11px] t-muted">最大回撤</div>
          <div className="text-lg font-semibold mono mt-0.5 t-down">{m.max_drawdown_pct.toFixed(2)}%</div>
          <div className="text-[10px] t-muted mono mt-0.5 truncate">
            {m.max_drawdown_start && m.max_drawdown_end
              ? `${m.max_drawdown_start.slice(5)} ~ ${m.max_drawdown_end.slice(5)}`
              : "无明显回撤"}
          </div>
        </div>

        <div className="t-card p-3">
          <div className="text-[11px] t-muted">夏普 / 卡玛比率</div>
          <div className="text-lg font-semibold mono mt-0.5 t-strong">{m.sharpe_ratio.toFixed(2)}</div>
          <div className="text-[11px] t-muted mono mt-0.5">Calmar {m.calmar_ratio.toFixed(2)}</div>
        </div>

        <div className="t-card p-3">
          <div className="text-[11px] t-muted">交易胜率 / 盈亏比</div>
          <div className="text-lg font-semibold mono mt-0.5 t-strong">{m.win_rate_pct.toFixed(1)}%</div>
          <div className="text-[11px] t-muted mono mt-0.5">盈亏比 {m.profit_loss_ratio.toFixed(2)}</div>
        </div>

        <div className="t-card p-3">
          <div className="text-[11px] t-muted">成交与涨跌停约束</div>
          <div className="text-lg font-semibold mono mt-0.5 t-strong">{m.total_trades} 笔</div>
          <div className="text-[11px] t-muted mono mt-0.5">
            涨停拒买 {m.rejected_buys} · 跌停顺延 {m.deferred_sells}
          </div>
        </div>
      </div>
    </div>
  );
};
