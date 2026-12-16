from __future__ import annotations

from typing import Any

PRESET_STRATEGIES: list[dict[str, Any]] = [
    {
        "strategy_id": "preset_vol_breakout_20d",
        "name": "放量突破 20 日新高",
        "description": "经典趋势突破：非 ST 标的放量创 20 日新高，MACD 处于多头区间且成交活跃。",
        "strategy_type": "condition",
        "condition_group": {
            "logic": "AND",
            "rules": [
                {"field": "is_st", "op": "==", "value": False},
                {"field": "breakout_20d_high", "op": "==", "value": True},
                {"field": "volume_ratio_5d", "op": ">=", "value": 1.3},
                {"field": "change_pct", "op": ">=", "value": 1.5},
            ],
            "groups": [],
        },
        "sort_spec": {"field": "volume_ratio_5d", "direction": "desc"},
        "max_candidates": 30,
        "live_only": False,
        "live_only_reasons": [],
    },
    {
        "strategy_id": "preset_ma_bull_pullback",
        "name": "均线多头回踩企稳",
        "description": "中线趋势策略：MA5 > MA20 且站上 MA10，近 5 日适度回踩后温和放量。",
        "strategy_type": "condition",
        "condition_group": {
            "logic": "AND",
            "rules": [
                {"field": "is_st", "op": "==", "value": False},
                {"field": "ma5_above_ma20", "op": "==", "value": True},
                {"field": "close_above_ma10", "op": "==", "value": True},
                {"field": "change_pct", "op": ">=", "value": 0.5},
                {"field": "change_pct", "op": "<=", "value": 6.0},
            ],
            "groups": [],
        },
        "sort_spec": {"field": "return_20d", "direction": "desc"},
        "max_candidates": 30,
        "live_only": False,
        "live_only_reasons": [],
    },
    {
        "strategy_id": "preset_rsi_oversold_rebound",
        "name": "RSI 超卖企稳反弹",
        "description": "均值回归策略：RSI(14) <= 38 处于低位区间且当日翻红放量，捕捉左侧企稳反抽。",
        "strategy_type": "condition",
        "condition_group": {
            "logic": "AND",
            "rules": [
                {"field": "is_st", "op": "==", "value": False},
                {"field": "rsi14", "op": "<=", "value": 38.0},
                {"field": "change_pct", "op": ">=", "value": 0.5},
            ],
            "groups": [],
        },
        "sort_spec": {"field": "rsi14", "direction": "asc"},
        "max_candidates": 30,
        "live_only": False,
        "live_only_reasons": [],
    },
    {
        "strategy_id": "preset_lhb_inst_net_buy",
        "name": "龙虎榜机构净买",
        "description": "资金跟随策略：近 5 日龙虎榜机构净买入 >= 0.3 亿元且趋势在 MA20 上方。",
        "strategy_type": "condition",
        "condition_group": {
            "logic": "AND",
            "rules": [
                {"field": "is_st", "op": "==", "value": False},
                {"field": "lhb_5d_inst_net_yi", "op": ">=", "value": 0.3},
                {"field": "close_above_ma20", "op": "==", "value": True},
            ],
            "groups": [],
        },
        "sort_spec": {"field": "lhb_5d_inst_net_yi", "direction": "desc"},
        "max_candidates": 25,
        "live_only": False,
        "live_only_reasons": [],
    },
    {
        "strategy_id": "preset_momentum_strength",
        "name": "强势动量与 MACD 共振",
        "description": "动量因子策略：近 20 日涨幅领先、MACD 红柱且非 ST，适合轮动回测。",
        "strategy_type": "condition",
        "condition_group": {
            "logic": "AND",
            "rules": [
                {"field": "is_st", "op": "==", "value": False},
                {"field": "return_20d", "op": ">=", "value": 5.0},
                {"field": "macd_hist", "op": ">", "value": 0.0},
                {"field": "close_above_ma20", "op": "==", "value": True},
            ],
            "groups": [],
        },
        "sort_spec": {"field": "return_20d", "direction": "desc"},
        "max_candidates": 20,
        "live_only": False,
        "live_only_reasons": [],
    },
    {
        "strategy_id": "preset_hot_concept_momentum",
        "name": "热点算力概念动量（仅实盘）",
        "description": "基于当前静态概念标签筛选强势算力/AI 标的；因概念成分无历史时点切片，自动标记 live_only 禁止穿越回测。",
        "strategy_type": "condition",
        "condition_group": {
            "logic": "AND",
            "rules": [
                {"field": "concepts", "op": "contains", "value": "算力"},
                {"field": "change_pct", "op": ">=", "value": 2.0},
            ],
            "groups": [],
        },
        "sort_spec": {"field": "change_pct", "direction": "desc"},
        "max_candidates": 30,
        "live_only": True,
        "live_only_reasons": ["当前概念成分表仅为静态快照，无历史时点映射，禁止穿越回测"],
    },
]
