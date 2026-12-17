from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.crypto import SecretBox
from app.storage.sqlite import SQLiteStore
from app.timemachine.models import (
    ReviewNoteCreateRequest,
    ReviewNoteUpdateRequest,
    grade_prediction,
)
from app.timemachine.store import TimeMachineStore


def test_grade_prediction_thresholds() -> None:
    # 5-day horizon threshold: +-2.0%
    assert grade_prediction(2.0, 5, "BULLISH") == (True, "BULLISH")
    assert grade_prediction(1.9, 5, "NEUTRAL") == (True, "NEUTRAL")
    assert grade_prediction(-1.99, 5, "NEUTRAL") == (True, "NEUTRAL")
    assert grade_prediction(-2.0, 5, "BEARISH") == (True, "BEARISH")
    assert grade_prediction(2.0, 5, "NEUTRAL") == (False, "BULLISH")

    # 10-day horizon threshold: +-3.0%
    assert grade_prediction(2.9, 10, "BULLISH") == (False, "NEUTRAL")
    assert grade_prediction(3.0, 10, "BULLISH") == (True, "BULLISH")
    assert grade_prediction(-3.0, 10, "BEARISH") == (True, "BEARISH")
    assert grade_prediction(-2.9, 10, "NEUTRAL") == (True, "NEUTRAL")

    # 20-day horizon threshold: +-5.0%
    assert grade_prediction(5.0, 20, "BULLISH") == (True, "BULLISH")
    assert grade_prediction(4.9, 20, "BULLISH") == (False, "NEUTRAL")
    assert grade_prediction(-5.0, 20, "BEARISH") == (True, "BEARISH")
    assert grade_prediction(-5.1, 20, "BEARISH") == (True, "BEARISH")


@pytest.mark.asyncio
async def test_stats_blind_only_excludes_custom_nonblind_and_repeats(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()
    store = TimeMachineStore(sqlite.session_factory)

    # 1. Strict blind random hit
    d1 = await store.create_drill(
        ts_code="300308.SZ",
        stock_name="中际旭创",
        as_of_date="2023-05-10",
        window_size=20,
        blind_mode=True,
        source_type="random",
        scenario_id=None,
        is_repeat=False,
        counts_for_stats=True,
        context_pack={"market_breadth": {"up_count": 3000, "down_count": 1800}},
        future_bars=[{"trade_date": "2023-05-11", "close": 100.0}],
    )
    rev1 = await store.mark_drill_revealed(
        d1["drill_id"],
        prediction="BULLISH",
        horizon=10,
        rationale="放量站稳均线",
        setup_tags=["放量突破", "AI算力"],
        actual_return_pct=8.5,
        is_correct=True,
        analog_summary={"sample_count": 10, "win_rate": 70.0},
    )
    assert rev1["status"] == "revealed"

    # Re-revealing same drill must be idempotent
    rev1_again = await store.mark_drill_revealed(
        d1["drill_id"],
        prediction="BEARISH",
        horizon=20,
        rationale="changed",
        setup_tags=["错误标签"],
        actual_return_pct=-9.0,
        is_correct=False,
        analog_summary={},
    )
    assert rev1_again["prediction"] == "BULLISH"
    assert rev1_again["is_correct"] is True

    await store.update_drill_ai_critique(d1["drill_id"], "顺势放量执行到位。")
    fetched1 = await store.get_drill(d1["drill_id"])
    assert fetched1 is not None
    assert fetched1["ai_critique"] == "顺势放量执行到位。"

    # 2. Strict blind classic miss
    d2 = await store.create_drill(
        ts_code="002371.SZ",
        stock_name="北方华创",
        as_of_date="2024-02-20",
        window_size=20,
        blind_mode=True,
        source_type="classic",
        scenario_id="classic_01",
        is_repeat=False,
        counts_for_stats=True,
        context_pack={},
        future_bars=[],
    )
    await store.mark_drill_revealed(
        d2["drill_id"],
        prediction="BULLISH",
        horizon=5,
        rationale="追涨",
        setup_tags=["放量突破", "缩量回踩"],
        actual_return_pct=-3.5,
        is_correct=False,
        analog_summary={},
    )

    # 3. Custom drill hit (excluded when blind_only=True)
    d3 = await store.create_drill(
        ts_code="600519.SH",
        stock_name="贵州茅台",
        as_of_date="2024-03-01",
        window_size=20,
        blind_mode=True,
        source_type="custom",
        scenario_id=None,
        is_repeat=False,
        counts_for_stats=False,
        context_pack={},
        future_bars=[],
    )
    await store.mark_drill_revealed(
        d3["drill_id"],
        prediction="BEARISH",
        horizon=20,
        rationale="高位承压",
        setup_tags=["高位滞涨"],
        actual_return_pct=-7.0,
        is_correct=True,
        analog_summary={},
    )

    # 4. Non-blind random drill hit (excluded when blind_only=True)
    d4 = await store.create_drill(
        ts_code="000001.SZ",
        stock_name="平安银行",
        as_of_date="2024-04-01",
        window_size=20,
        blind_mode=False,
        source_type="random",
        scenario_id=None,
        is_repeat=False,
        counts_for_stats=False,
        context_pack={},
        future_bars=[],
    )
    await store.mark_drill_revealed(
        d4["drill_id"],
        prediction="NEUTRAL",
        horizon=10,
        rationale="窄幅震荡",
        setup_tags=["均线粘合"],
        actual_return_pct=1.0,
        is_correct=True,
        analog_summary={},
    )

    # 5. Repeat classic drill hit (excluded when blind_only=True)
    d5 = await store.create_drill(
        ts_code="002371.SZ",
        stock_name="北方华创",
        as_of_date="2024-02-20",
        window_size=20,
        blind_mode=True,
        source_type="classic",
        scenario_id="classic_01",
        is_repeat=True,
        counts_for_stats=False,
        context_pack={},
        future_bars=[],
    )
    await store.mark_drill_revealed(
        d5["drill_id"],
        prediction="BULLISH",
        horizon=5,
        rationale="二刷",
        setup_tags=["放量突破"],
        actual_return_pct=4.0,
        is_correct=True,
        analog_summary={},
    )

    # 6. Pending drill must be ignored in all stats
    await store.create_drill(
        ts_code="300750.SZ",
        stock_name="宁德时代",
        as_of_date="2024-05-01",
        window_size=20,
        blind_mode=True,
        source_type="random",
        scenario_id=None,
        is_repeat=False,
        counts_for_stats=True,
        context_pack={},
        future_bars=[],
    )

    assert await store.has_revealed_drill_for("classic_01", "002371.SZ", "2024-02-20") is True
    assert await store.has_revealed_drill_for(None, "300308.SZ", "2023-05-10") is True
    assert await store.has_revealed_drill_for(None, "300750.SZ", "2024-05-01") is False
    assert await store.list_completed_scenario_ids() == {"classic_01"}

    stats_blind = await store.get_stats(blind_only=True)
    assert stats_blind.blind_only is True
    assert stats_blind.total_drills == 2
    assert stats_blind.win_count == 1
    assert stats_blind.win_rate == 50.0
    assert stats_blind.recent_20_win_rate == 50.0
    assert stats_blind.current_streak == 0
    assert stats_blind.max_streak == 1

    tag_map = {item.tag: item for item in stats_blind.setup_tag_stats}
    assert set(tag_map.keys()) == {"AI算力", "放量突破", "缩量回踩"}
    assert tag_map["AI算力"].sample_count == 1
    assert tag_map["AI算力"].win_rate == 100.0
    assert tag_map["AI算力"].avg_return_pct == 8.5
    assert tag_map["放量突破"].sample_count == 2
    assert tag_map["放量突破"].win_rate == 50.0
    assert tag_map["放量突破"].avg_return_pct == 2.5
    assert tag_map["缩量回踩"].sample_count == 1
    assert tag_map["缩量回踩"].win_rate == 0.0
    assert tag_map["缩量回踩"].avg_return_pct == -3.5
    assert [t.tag for t in stats_blind.setup_tag_stats] == ["AI算力", "放量突破", "缩量回踩"]

    assert [(p.index, p.cumulative_win_rate, p.is_correct) for p in stats_blind.accuracy_trend] == [
        (1, 100.0, True),
        (2, 50.0, False),
    ]

    dir_map = {b.bucket: b for b in stats_blind.by_direction}
    assert dir_map["BULLISH"].sample_count == 2
    assert dir_map["BULLISH"].win_count == 1
    assert dir_map["BULLISH"].win_rate == 50.0

    horizon_map = {b.bucket: b for b in stats_blind.by_horizon}
    assert horizon_map["10"].sample_count == 1
    assert horizon_map["10"].win_rate == 100.0
    assert horizon_map["5"].sample_count == 1
    assert horizon_map["5"].win_rate == 0.0

    stats_all = await store.get_stats(blind_only=False)
    assert stats_all.blind_only is False
    assert stats_all.total_drills == 5
    assert stats_all.win_count == 4
    assert stats_all.win_rate == 80.0
    assert stats_all.current_streak == 3
    assert stats_all.max_streak == 3

    await sqlite.close()


@pytest.mark.asyncio
async def test_stats_empty_and_recent_20_window(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()
    store = TimeMachineStore(sqlite.session_factory)

    empty_stats = await store.get_stats(blind_only=True)
    assert empty_stats.total_drills == 0
    assert empty_stats.win_rate == 0.0
    assert empty_stats.recent_20_win_rate == 0.0
    assert empty_stats.current_streak == 0
    assert empty_stats.max_streak == 0
    assert len(empty_stats.by_direction) == 3
    assert len(empty_stats.by_horizon) == 3

    # First 5 drills are misses; next 20 drills are hits -> recent_20_win_rate == 100.0
    for idx in range(25):
        drill = await store.create_drill(
            ts_code=f"300{idx:03d}.SZ",
            stock_name=f"测试{idx}",
            as_of_date="2024-01-10",
            window_size=20,
            blind_mode=True,
            source_type="random",
            scenario_id=None,
            is_repeat=False,
            counts_for_stats=True,
            context_pack={},
            future_bars=[],
        )
        is_hit = idx >= 5
        await store.mark_drill_revealed(
            drill["drill_id"],
            prediction="BULLISH",
            horizon=10,
            rationale="",
            setup_tags=[],
            actual_return_pct=4.0 if is_hit else -4.0,
            is_correct=is_hit,
            analog_summary={},
        )

    stats = await store.get_stats(blind_only=True)
    assert stats.total_drills == 25
    assert stats.win_count == 20
    assert stats.win_rate == 80.0
    assert stats.recent_20_win_rate == 100.0
    assert stats.current_streak == 20
    assert stats.max_streak == 20

    await sqlite.close()


@pytest.mark.asyncio
async def test_review_notes_crud_and_obsidian_markdown_export(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()
    store = TimeMachineStore(sqlite.session_factory)

    analog_note = await store.create_note(
        ReviewNoteCreateRequest(
            note_type="analog",
            ts_code="300308.SZ",
            stock_name="中际旭创",
            trade_date="2024-02-28",
            title='中际旭创: "CPO" #突破 [复盘]\n多行标题',
            content_md="同题材历史分身胜率较高，关注量能延续性。",
            tags=["放量突破", "AI:算力"],
            verdict="BULLISH",
            horizon=10,
            outcome_pct=6.8,
            is_correct=True,
            snapshot={
                "analog_summary": {
                    "sample_count": 10,
                    "win_rate": 70.0,
                    "median_return": 6.4,
                    "profit_loss_ratio": 2.1,
                    "median_max_drawdown": -4.2,
                }
            },
            ai_summary="量价共振明显，回踩不破 5 日线可继续持有。",
        )
    )

    drill_note = await store.create_note(
        ReviewNoteCreateRequest(
            note_type="drill",
            ts_code="002371.SZ",
            stock_name="北方华创",
            trade_date="2024-03-15",
            title="北方华创盲测复盘",
            content_md="错判主升力度，低估了板块联动效应。",
            tags=["高位滞涨"],
            verdict="BEARISH",
            horizon=10,
            outcome_pct=4.2,
            is_correct=False,
            snapshot={
                "rationale": "缩量以为见顶",
                "context": {
                    "market_breadth": {"up_count": 3200, "down_count": 1800, "limit_up_est": 65}
                },
            },
            ai_summary="强势股缩量未必见顶，需结合板块梯队判断。",
        ),
        drill_id="drill_test_1",
    )

    # Duplicate create_note for same drill_id returns the existing note
    dup_note = await store.create_note(
        ReviewNoteCreateRequest(
            note_type="drill",
            ts_code="002371.SZ",
            stock_name="北方华创",
            trade_date="2024-03-15",
            title="重复创建",
        ),
        drill_id="drill_test_1",
    )
    assert dup_note.note_id == drill_note.note_id
    by_drill = await store.get_note_by_drill("drill_test_1")
    assert by_drill is not None and by_drill.note_id == drill_note.note_id

    # Filtering tests
    total_all, all_items = await store.list_notes()
    assert total_all == 2 and len(all_items) == 2

    total_analog, analog_items = await store.list_notes(note_type="analog")
    assert total_analog == 1 and analog_items[0].note_id == analog_note.note_id

    total_tag_exact, tag_items = await store.list_notes(tag="放量突破")
    assert total_tag_exact == 1 and tag_items[0].note_id == analog_note.note_id
    total_tag_partial, _ = await store.list_notes(tag="突破")
    assert total_tag_partial == 0

    total_hit, hit_items = await store.list_notes(result="hit")
    assert total_hit == 1 and hit_items[0].note_id == analog_note.note_id

    total_miss, miss_items = await store.list_notes(result="miss")
    assert total_miss == 1 and miss_items[0].note_id == drill_note.note_id

    total_search, search_items = await store.list_notes(search="错判主升")
    assert total_search == 1 and search_items[0].note_id == drill_note.note_id

    total_paged, paged_items = await store.list_notes(limit=1, offset=1)
    assert total_paged == 2 and len(paged_items) == 1

    # Update test
    updated = await store.update_note(
        analog_note.note_id,
        ReviewNoteUpdateRequest(
            title='中际旭创: "CPO" 更新标题',
            content_md="补充复盘：次日放量高开确认突破有效。",
            tags=["放量突破", "主升二波"],
        ),
    )
    assert updated is not None
    assert updated.title == '中际旭创: "CPO" 更新标题'
    assert updated.tags == ["放量突破", "主升二波"]

    # Markdown export test (single & batch)
    md_single = store.render_notes_markdown([analog_note])
    assert md_single.startswith("---\n")
    parts = md_single.split("---\n", 2)
    assert len(parts) == 3
    fm_lines = parts[1].strip().splitlines()
    # Title with quotes, colon, brackets, and newline must stay safely on one quoted YAML line
    title_line = next(line for line in fm_lines if line.startswith("title:"))
    parsed_title = json.loads(title_line.split("title:", 1)[1].strip())
    assert parsed_title == analog_note.title
    assert "ts_code: \"300308.SZ\"" in parts[1]
    assert "note_type: \"analog\"" in parts[1]
    assert "prediction: \"BULLISH\"" in parts[1]
    assert "outcome_pct: 6.8" in parts[1]
    assert "is_correct: true" in parts[1]

    for heading in ("## 判断依据", "## 历史背景", "## 历史分身统计", "## 复盘笔记", "## AI 点评"):
        assert heading in md_single

    md_batch = store.render_notes_markdown([updated, drill_note])
    assert "300308.SZ" in md_batch and "002371.SZ" in md_batch
    assert "缩量以为见顶" in md_batch

    # Delete test
    assert await store.delete_note(analog_note.note_id) is True
    assert await store.get_note(analog_note.note_id) is None
    assert await store.delete_note(analog_note.note_id) is False

    await sqlite.close()
