from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal, Optional

from app.timemachine.models import ClassicScenarioPublic


@dataclass(frozen=True)
class ClassicScenarioSpec:
    """Curated historical A-share battle with blind and revealed dual copy."""

    scenario_id: str
    ts_code: str
    stock_name: str
    as_of_date: date
    window_size: int
    difficulty: Literal["easy", "medium", "hard"]
    archetype_tags: list[str]
    blind_title: str
    blind_background: str
    revealed_title: str
    revealed_background: str


CLASSIC_SCENARIOS: list[ClassicScenarioSpec] = [
    ClassicScenarioSpec(
        scenario_id="classic_policy_reversal",
        ts_code="300059.SZ",
        stock_name="东方财富",
        as_of_date=date(2024, 9, 25),
        window_size=20,
        difficulty="easy",
        archetype_tags=["政策反转", "放量突破"],
        blind_title="政策催化后的放量反转临界点",
        blind_background="前期持续阴跌缩量筑底，近期高权重板块受宏观政策组合拳刺激连续放量上攻，标的放量突破前高阻力位，短线分歧与加速并存。",
        revealed_title="东方财富 · 9·24 政策反转行情启动窗口",
        revealed_background="2024年9月下旬宏观与资本市场重磅政策密集落地，作为高弹性互联网券商龙头，东方财富（300059.SZ）放量突破长期盘整区间并开启主升浪。",
    ),
    ClassicScenarioSpec(
        scenario_id="classic_main_wave_breakout",
        ts_code="300308.SZ",
        stock_name="中际旭创",
        as_of_date=date(2024, 6, 3),
        window_size=20,
        difficulty="medium",
        archetype_tags=["主升浪", "平台突破"],
        blind_title="高位震荡箱体后的二次放量突破",
        blind_background="前期已走出一轮显著趋势行情，随后在均线附近维持强势横盘消化获利盘；T0 当日伴随成交额放大尝试摆脱震荡平台。",
        revealed_title="中际旭创 · AI 算力硬件平台突破主升浪",
        revealed_background="2024年6月初，海外大模型算力需求与高速光模块景气度持续验证，中际旭创（300308.SZ）结束高位横盘整固，放量突破并走出二次主升段。",
    ),
    ClassicScenarioSpec(
        scenario_id="classic_volume_dry_pullback",
        ts_code="002371.SZ",
        stock_name="北方华创",
        as_of_date=date(2024, 3, 15),
        window_size=30,
        difficulty="medium",
        archetype_tags=["缩量回踩", "趋势支撑"],
        blind_title="上升通道中的缩量回踩均线测试",
        blind_background="中线保持多头排列，上一波放量拉升后连续数日缩量回撤至短期均线与前期突破颈线位附近，抛压明显衰减，面临方向选择。",
        revealed_title="北方华创 · 趋势缩量回踩与二波承接",
        revealed_background="2024年3月中旬，半导体设备龙头北方华创（002371.SZ）在趋势上涨后缩量回踩关键均线支撑，考验市场对国产替代景气度的承接力度。",
    ),
    ClassicScenarioSpec(
        scenario_id="classic_high_volume_distribution",
        ts_code="600519.SH",
        stock_name="贵州茅台",
        as_of_date=date(2024, 6, 14),
        window_size=30,
        difficulty="hard",
        archetype_tags=["放量分歧", "破位承压"],
        blind_title="权重核心资产高位放量破位分歧",
        blind_background="白马权重标的在平台震荡末端出现连续放量下行，部分防御资金尝试抄底但反弹乏力，均线系统转为压制，需判断止跌还是延续寻底。",
        revealed_title="贵州茅台 · 批价波动引发的放量下探",
        revealed_background="2024年6月中旬，飞天茅台渠道批价回落引发基本面与估值锚分歧，贵州茅台（600519.SH）跌破前期支撑平台，量能放大考验中线买盘。",
    ),
    ClassicScenarioSpec(
        scenario_id="classic_earnings_catalyst",
        ts_code="300750.SZ",
        stock_name="宁德时代",
        as_of_date=date(2024, 3, 11),
        window_size=20,
        difficulty="easy",
        archetype_tags=["业绩催化", "跳空转强"],
        blind_title="基本面预期修正下的大阳线转强",
        blind_background="标的经历长期单边调整后在底部区间构筑双底雏形，受盈利预期与机构评级上调催化，放量收出标志性长阳并站上中期均线。",
        revealed_title="宁德时代 · 机构评级上调与基本面拐点长阳",
        revealed_background="2024年3月11日，受益于外资机构上调目标价及排产回暖预期，宁德时代（300750.SZ）放量飙升逾14%，确立阶段性底部反转。",
    ),
    ClassicScenarioSpec(
        scenario_id="classic_ice_point_reversal",
        ts_code="002594.SZ",
        stock_name="比亚迪",
        as_of_date=date(2024, 2, 6),
        window_size=30,
        difficulty="medium",
        archetype_tags=["情绪冰点", "反包反转"],
        blind_title="市场情绪冰点期的放量长阳反包",
        blind_background="大盘与板块经历连续急跌踩踏，恐慌情绪达到极值后突然迎来资金大规模回补，标的在低位收出带量反包阳线，博弈持续性与二次回踩风险。",
        revealed_title="比亚迪 · 流动性冰点见底与权重反包",
        revealed_background="2024年2月初市场经历小微盘流动性冲击后触及情绪冰点，2月6日大资金入场修复，比亚迪（002594.SZ）低位放量反包开启修复行情。",
    ),
    ClassicScenarioSpec(
        scenario_id="classic_trend_acceleration",
        ts_code="601138.SH",
        stock_name="工业富联",
        as_of_date=date(2025, 2, 12),
        window_size=20,
        difficulty="hard",
        archetype_tags=["趋势加速", "高位博弈"],
        blind_title="强趋势标的连阳加速后的盈亏比考验",
        blind_background="标的沿短期均线持续推升并出现跳空加速特征，换手率显著抬升，市场分歧围绕“强者恒强延续”还是“短期情绪过热回吐”展开。",
        revealed_title="工业富联 · 算力硬件轮动中的趋势加速",
        revealed_background="2025年2月中旬，受国产大模型带动算力产业链重估影响，工业富联（601138.SH）震荡走强并呈现趋势加速特征，考验追高与持仓定力。",
    ),
    ClassicScenarioSpec(
        scenario_id="classic_oversold_bounce",
        ts_code="000063.SZ",
        stock_name="中兴通讯",
        as_of_date=date(2025, 4, 10),
        window_size=45,
        difficulty="hard",
        archetype_tags=["超跌反弹", "跳空修复"],
        blind_title="系统性急跌后的超跌企稳与缺口修复",
        blind_background="受外部突发冲击影响标的连续下挫并留下向下跳空缺口，随后在低位出现企稳回升阳线，需辨别是弱势反抽还是有效企稳。",
        revealed_title="中兴通讯 · 外部冲击急跌后的超跌修复窗口",
        revealed_background="2025年4月上旬外部关税冲击引发市场剧烈波动，中兴通讯（000063.SZ）急跌后在4月10日迎来企稳反弹，博弈缺口回补空间。",
    ),
]


def list_public_scenarios(
    completed_ids: Optional[set[str]] = None,
) -> list[ClassicScenarioPublic]:
    """Return strictly anonymized public metadata for all classic scenarios."""
    done = completed_ids or set()
    return [
        ClassicScenarioPublic(
            scenario_id=spec.scenario_id,
            blind_title=spec.blind_title,
            difficulty=spec.difficulty,
            archetype_tags=list(spec.archetype_tags),
            blind_background=spec.blind_background,
            completed=spec.scenario_id in done,
        )
        for spec in CLASSIC_SCENARIOS
    ]


def get_scenario(scenario_id: str) -> Optional[ClassicScenarioSpec]:
    """Look up a curated classic scenario by ID."""
    for spec in CLASSIC_SCENARIOS:
        if spec.scenario_id == scenario_id:
            return spec
    return None
