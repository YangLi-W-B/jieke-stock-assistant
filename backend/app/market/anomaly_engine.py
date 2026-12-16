from __future__ import annotations

import uuid
from collections import deque
from datetime import datetime, timedelta
from typing import Optional

from app.core.calendar import SHANGHAI_TZ
from app.domain.models import AnomalyEvent, RealtimeQuote
from app.market.notifier import NotifierService
from app.storage.sqlite import SQLiteStore
from app.ws.hub import WebSocketHub


class AnomalyEngine:
    """Stateful intraday anomaly detector running purely on canonical RealtimeQuotes with cooldown dedup."""

    def __init__(
        self,
        sqlite: SQLiteStore,
        ws_hub: WebSocketHub,
        notifier: NotifierService,
        *,
        cooldown_seconds: int = 300,
    ) -> None:
        self.sqlite = sqlite
        self.ws_hub = ws_hub
        self.notifier = notifier
        self.cooldown_seconds = max(30, cooldown_seconds)
        # Rolling 6-minute price history per stock: ts_code -> deque[(datetime, price, is_limit_up)]
        self._history: dict[str, deque[tuple[datetime, float, bool]]] = {}
        # Dedup map: (ts_code, rule_id) -> last triggered timestamp
        self._last_fired: dict[tuple[str, str], datetime] = {}

    def _in_cooldown(self, key: tuple[str, str], now: datetime) -> bool:
        prev = self._last_fired.get(key)
        if prev is None:
            return False
        return (now - prev).total_seconds() < self.cooldown_seconds

    def _mark_fired(self, key: tuple[str, str], now: datetime) -> None:
        self._last_fired[key] = now

    async def evaluate_quotes(
        self,
        quotes: list[RealtimeQuote],
        *,
        now: Optional[datetime] = None,
    ) -> list[AnomalyEvent]:
        if not quotes:
            return []
        ts = now or datetime.now(SHANGHAI_TZ)
        custom_rules = await self.sqlite.list_anomaly_rules(enabled_only=True)
        emitted: list[AnomalyEvent] = []

        for q in quotes:
            if q.price <= 0:
                continue
            hist = self._history.setdefault(q.ts_code, deque(maxlen=60))
            cutoff = ts - timedelta(minutes=6)
            while hist and hist[0][0] < cutoff:
                hist.popleft()

            prev_point = hist[-1] if hist else None
            # Find baseline within last 5 minutes (oldest point within 5m window)
            window_5m = ts - timedelta(minutes=5)
            base_point = next((pt for pt in hist if pt[0] >= window_5m), None)

            candidates: list[tuple[str, str, str, str, dict]] = []

            # 1. Built-in 5-min surge / plunge (>= +3.0% / <= -3.0%)
            if base_point and base_point[1] > 0:
                delta_pct = round((q.price - base_point[1]) / base_point[1] * 100.0, 2)
                if delta_pct >= 3.0:
                    candidates.append((
                        "builtin_5min_surge",
                        "5min_surge",
                        "HIGH",
                        f"{q.name}（{q.ts_code}）5分钟急拉 {delta_pct:+.2f}%，现价 {q.price:.2f}（涨幅 {q.change_pct:+.2f}%）",
                        {"delta_5m_pct": delta_pct, "price": q.price, "change_pct": q.change_pct},
                    ))
                elif delta_pct <= -3.0:
                    candidates.append((
                        "builtin_5min_plunge",
                        "5min_plunge",
                        "WARN",
                        f"{q.name}（{q.ts_code}）5分钟急跌 {delta_pct:+.2f}%，现价 {q.price:.2f}（涨幅 {q.change_pct:+.2f}%）",
                        {"delta_5m_pct": delta_pct, "price": q.price, "change_pct": q.change_pct},
                    ))

            # 2. Built-in Limit-Up Seal & Broken Board transitions
            if prev_point is not None:
                was_limit_up = prev_point[2]
                if not was_limit_up and q.is_limit_up:
                    candidates.append((
                        "builtin_limit_up_seal",
                        "limit_up_seal",
                        "HIGH",
                        f"{q.name}（{q.ts_code}）封板涨停，现价 {q.price:.2f}（{q.change_pct:+.2f}%）",
                        {"price": q.price, "change_pct": q.change_pct},
                    ))
                elif was_limit_up and not q.is_limit_up:
                    candidates.append((
                        "builtin_broken_board",
                        "broken_board",
                        "HIGH",
                        f"{q.name}（{q.ts_code}）盘中炸板回落，现价 {q.price:.2f}（{q.change_pct:+.2f}%）",
                        {"price": q.price, "change_pct": q.change_pct},
                    ))

            # 3. Built-in Volume Spike (volume_ratio >= 3.5 and price moving >= +2%)
            if q.volume_ratio is not None and q.volume_ratio >= 3.5 and q.change_pct >= 2.0:
                candidates.append((
                    "builtin_volume_spike",
                    "volume_spike",
                    "INFO",
                    f"{q.name}（{q.ts_code}）放量异动，量比 {q.volume_ratio:.2f}，涨幅 {q.change_pct:+.2f}%",
                    {"volume_ratio": q.volume_ratio, "price": q.price, "change_pct": q.change_pct},
                ))

            # 4. User Custom Rules
            for rule in custom_rules:
                if rule["ts_code"] and rule["ts_code"] != q.ts_code:
                    continue
                rt = rule["rule_type"]
                th = float(rule["threshold"])
                hit = False
                if rt == "price_above" and q.price >= th:
                    hit = True
                elif rt == "price_below" and q.price <= th:
                    hit = True
                elif rt == "change_pct_above" and q.change_pct >= th:
                    hit = True
                elif rt == "change_pct_below" and q.change_pct <= th:
                    hit = True
                elif rt == "volume_ratio_above" and q.volume_ratio is not None and q.volume_ratio >= th:
                    hit = True
                if hit:
                    candidates.append((
                        rule["rule_id"],
                        rt,
                        rule["severity"],
                        f"触发自定义规则「{rule['name']}」：{q.name}（{q.ts_code}）现价 {q.price:.2f}，涨幅 {q.change_pct:+.2f}%",
                        {"threshold": th, "price": q.price, "change_pct": q.change_pct, "volume_ratio": q.volume_ratio},
                    ))

            hist.append((ts, q.price, q.is_limit_up))

            for rule_id, rule_type, severity, summary, metrics in candidates:
                key = (q.ts_code, rule_id)
                if self._in_cooldown(key, ts):
                    continue
                self._mark_fired(key, ts)
                ev = AnomalyEvent(
                    event_id=f"anom_{uuid.uuid4().hex[:12]}",
                    ts_code=q.ts_code,
                    name=q.name or q.ts_code,
                    triggered_at=ts,
                    rule_id=rule_id,
                    rule_type=rule_type,
                    severity=severity,  # type: ignore[arg-type]
                    summary=summary,
                    metrics=metrics,
                )
                await self.sqlite.save_anomaly_event(ev)
                await self.ws_hub.broadcast("anomaly.alert", "anomaly_event", ev.model_dump(mode="json"))
                await self.notifier.dispatch_anomaly(ev)
                emitted.append(ev)

        return emitted
