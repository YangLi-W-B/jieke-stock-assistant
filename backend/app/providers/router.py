from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Optional

from app.core.calendar import SHANGHAI_TZ
from app.domain.models import Capability, DataEnvelope
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.storage.sqlite import SQLiteStore

logger = logging.getLogger(__name__)


class ProviderUnavailableError(RuntimeError):
    """Raised when all enabled providers for a capability fail and no cache exists."""


@dataclass
class _HealthStats:
    total_calls: int = 0
    failed_calls: int = 0
    consecutive_failures: int = 0
    last_latency_ms: Optional[int] = None
    cooldown_until: float = 0.0
    half_open_in_flight: bool = False
    last_error: str = ""

    @property
    def success_rate(self) -> Optional[float]:
        if self.total_calls == 0:
            return None
        return round((self.total_calls - self.failed_calls) / self.total_calls * 100, 1)


def _is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("429", "too many requests", "rate limit", "403", "forbidden"))


DEFAULT_CAPABILITY_TIMEOUTS: dict[Capability, float] = {
    Capability.REALTIME_QUOTE: 4.0,
    Capability.INTRADAY_MINUTE: 3.5,
    Capability.SECTOR_AND_HEATMAP: 4.5,
    Capability.FUND_FLOW: 4.5,
    Capability.LIMIT_UP_POOL: 4.5,
    Capability.DRAGON_TIGER: 5.0,
    Capability.DRAGON_TIGER_SEATS: 5.0,
    Capability.NEWS_FLASH: 4.5,
    Capability.STOCK_NEWS: 4.0,
    Capability.STOCK_ANNOUNCEMENTS: 4.0,
    Capability.FINANCIAL_SUMMARY: 4.5,
}
_MAX_CACHE_SIZE = 512


@dataclass
class _CacheEntry:
    data: Any
    provider_id: str
    fetched_at: datetime
    stored_mono: float = field(default_factory=time.monotonic)


class DataRouter:
    """Routes capability calls by SQLite-configured priority with 60s circuit breaker & cache fallback."""

    def __init__(
        self,
        providers: dict[str, BaseDataProvider],
        sqlite_store: SQLiteStore,
        *,
        cooldown_seconds: int = 60,
    ) -> None:
        self.providers = providers
        self.sqlite_store = sqlite_store
        self.cooldown_seconds = cooldown_seconds
        self._health: dict[tuple[str, str], _HealthStats] = {}
        self._cache: dict[str, _CacheEntry] = {}
        self._inflight: dict[str, asyncio.Task[DataEnvelope[Any]]] = {}
        self._upstream_cooldowns: dict[str, float] = {}
        self._upstream_probes: set[str] = set()

    async def _ordered_candidates(self, capability: Capability) -> list[BaseDataProvider]:
        configs = await self.sqlite_store.list_provider_configs(decrypt=True)
        priorities = await self.sqlite_store.get_capability_priorities()
        ordered_ids = priorities.get(capability.value, list(self.providers.keys()))
        # Append any registered provider supporting the capability not explicitly listed
        for pid, prov in self.providers.items():
            if capability in prov.capabilities and pid not in ordered_ids:
                ordered_ids.append(pid)

        candidates: list[BaseDataProvider] = []
        for pid in ordered_ids:
            prov = self.providers.get(pid)
            if prov is None or capability not in prov.capabilities:
                continue
            cfg = configs.get(pid)
            enabled = cfg["enabled"] if cfg is not None else prov.default_enabled
            if not enabled:
                continue
            disabled_caps = set(cfg["disabled_capabilities"]) if cfg is not None else set()
            if capability.value in disabled_caps:
                continue
            prov.configure(cfg["config"] if cfg and cfg.get("config") else {})
            candidates.append(prov)
        return candidates

    async def aclose(self) -> None:
        pending = [task for task in self._inflight.values() if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._inflight.clear()
        for prov in self.providers.values():
            try:
                await prov.aclose()
            except Exception as exc:
                logger.debug("Provider %s aclose error: %s", prov.provider_id, exc)

    async def _is_provider_enabled(self, provider_id: str, capability: Capability) -> bool:
        prov = self.providers.get(provider_id)
        if prov is None or capability not in prov.capabilities:
            return False
        cfg = await self.sqlite_store.get_provider_config(provider_id, decrypt=False)
        enabled = cfg["enabled"] if cfg is not None else prov.default_enabled
        if not enabled:
            return False
        disabled_caps = set(cfg["disabled_capabilities"]) if cfg is not None else set()
        return capability.value not in disabled_caps

    async def fetch(
        self,
        capability: Capability,
        method_name: str,
        *args: Any,
        cache_key: Optional[str] = None,
        ttl_seconds: float = 0.0,
        per_attempt_timeout: Optional[float] = None,
        force_refresh: bool = False,
        exclude_providers: Optional[set[str]] = None,
        accept: Optional[Callable[[Any], bool]] = None,
        on_rejected: Optional[Callable[[str, Any], None]] = None,
        **kwargs: Any,
    ) -> DataEnvelope[Any]:
        if (
            cache_key
            and not force_refresh
            and not exclude_providers
            and ttl_seconds > 0
            and cache_key in self._cache
        ):
            entry = self._cache[cache_key]
            if (
                (time.monotonic() - entry.stored_mono) <= ttl_seconds
                and (accept is None or accept(entry.data))
                and await self._is_provider_enabled(entry.provider_id, capability)
            ):
                self._cache.pop(cache_key)
                self._cache[cache_key] = entry
                upstream_prov = self.providers.get(entry.provider_id)
                return DataEnvelope(
                    data=entry.data,
                    provider_id=entry.provider_id,
                    upstream_id=upstream_prov.upstream_key(capability) if upstream_prov is not None else None,
                    fetched_at=entry.fetched_at,
                    is_degraded=False,
                )

        if cache_key and not force_refresh and not exclude_providers:
            task = self._inflight.get(cache_key)
            if task is None or task.done():
                task = asyncio.create_task(
                    self._fetch_uncached(
                        capability,
                        method_name,
                        *args,
                        cache_key=cache_key,
                        per_attempt_timeout=per_attempt_timeout,
                        exclude_providers=exclude_providers,
                        accept=accept,
                        on_rejected=on_rejected,
                        **kwargs,
                    )
                )
                self._inflight[cache_key] = task

                def _cleanup(done_task: asyncio.Task[DataEnvelope[Any]], key: str = cache_key) -> None:
                    if self._inflight.get(key) is done_task:
                        self._inflight.pop(key, None)
                    if not done_task.cancelled():
                        done_task.exception()

                task.add_done_callback(_cleanup)
            return await asyncio.shield(task)

        return await self._fetch_uncached(
            capability,
            method_name,
            *args,
            cache_key=cache_key,
            per_attempt_timeout=per_attempt_timeout,
            exclude_providers=exclude_providers,
            accept=accept,
            on_rejected=on_rejected,
            **kwargs,
        )

    async def _fetch_uncached(
        self,
        capability: Capability,
        method_name: str,
        *args: Any,
        cache_key: Optional[str] = None,
        per_attempt_timeout: Optional[float] = None,
        exclude_providers: Optional[set[str]] = None,
        accept: Optional[Callable[[Any], bool]] = None,
        on_rejected: Optional[Callable[[str, Any], None]] = None,
        **kwargs: Any,
    ) -> DataEnvelope[Any]:
        candidates = await self._ordered_candidates(capability)
        if exclude_providers:
            candidates = [p for p in candidates if p.provider_id not in exclude_providers]
        errors: list[str] = []
        skipped_cooldown: list[BaseDataProvider] = []
        timeout = (
            (per_attempt_timeout if per_attempt_timeout > 0 else None)
            if per_attempt_timeout is not None
            else DEFAULT_CAPABILITY_TIMEOUTS.get(capability)
        )

        for idx, prov in enumerate(candidates):
            upstream = prov.upstream_key(capability)
            group_cooldown = self._upstream_cooldowns.get(upstream, 0.0)
            stat = self._health.setdefault((prov.provider_id, capability.value), _HealthStats())
            if max(stat.cooldown_until, group_cooldown) > time.monotonic() or upstream in self._upstream_probes:
                skipped_cooldown.append(prov)
                continue
            is_half_open_probe = stat.cooldown_until > 0.0
            if is_half_open_probe:
                if stat.half_open_in_flight:
                    skipped_cooldown.append(prov)
                    continue
                stat.half_open_in_flight = True
            if group_cooldown:
                self._upstream_probes.add(upstream)
            try:
                t0 = time.perf_counter()
                method = getattr(prov, method_name)
                coro = method(*args, **kwargs)
                data = await (asyncio.wait_for(coro, timeout=timeout) if timeout is not None else coro)
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                stat.total_calls += 1
                stat.consecutive_failures = 0
                stat.cooldown_until = 0.0
                stat.half_open_in_flight = False
                stat.last_latency_ms = elapsed_ms
                stat.last_error = ""
                self._upstream_cooldowns.pop(upstream, None)
                if accept is not None and not accept(data):
                    if on_rejected is not None:
                        on_rejected(prov.provider_id, data)
                    errors.append(f"{prov.provider_id}: response did not meet data requirements")
                    continue
                fetched_at = datetime.now(SHANGHAI_TZ)
                if cache_key:
                    if cache_key in self._cache:
                        self._cache.pop(cache_key)
                    elif len(self._cache) >= _MAX_CACHE_SIZE:
                        self._cache.pop(next(iter(self._cache)))
                    self._cache[cache_key] = _CacheEntry(
                        data=data,
                        provider_id=prov.provider_id,
                        fetched_at=fetched_at,
                        stored_mono=time.monotonic(),
                    )
                degraded_reasons = list(errors)
                if skipped_cooldown:
                    degraded_reasons.append(
                        f"primary_cooldown:{','.join(p.provider_id for p in skipped_cooldown)}"
                    )
                is_degraded = idx > 0 or bool(degraded_reasons)
                return DataEnvelope(
                    data=data,
                    provider_id=prov.provider_id,
                    upstream_id=upstream,
                    fetched_at=fetched_at,
                    is_degraded=is_degraded,
                    degraded_reason="; ".join(degraded_reasons) if degraded_reasons else None,
                )
            except asyncio.CancelledError:
                stat.half_open_in_flight = False
                raise
            except Exception as exc:
                stat.total_calls += 1
                stat.failed_calls += 1
                stat.consecutive_failures += 1
                stat.half_open_in_flight = False
                backoff_factor = min(4, 2 ** max(0, stat.consecutive_failures - 1))
                cooldown = self.cooldown_seconds * (backoff_factor if _is_rate_limit_error(exc) else min(2, backoff_factor))
                stat.cooldown_until = time.monotonic() + min(300, cooldown)
                response = getattr(exc, "response", None)
                if getattr(response, "status_code", None) in (403, 429):
                    retry_after = response.headers.get("Retry-After")
                    delay = float(cooldown)
                    if retry_after:
                        try:
                            delay = max(delay, float(retry_after))
                        except ValueError:
                            try:
                                retry_time = parsedate_to_datetime(retry_after)
                                delay = max(delay, (retry_time - datetime.now(retry_time.tzinfo)).total_seconds())
                            except (TypeError, ValueError, OverflowError):
                                pass
                    self._upstream_cooldowns[upstream] = time.monotonic() + delay
                err_msg = (
                    f"timeout after {timeout}s"
                    if isinstance(exc, asyncio.TimeoutError) and not str(exc)
                    else (str(exc) or type(exc).__name__)
                )
                stat.last_error = err_msg
                errors.append(f"{prov.provider_id}: {err_msg}")
                logger.warning("Provider %s failed on %s.%s: %s", prov.provider_id, capability.value, method_name, err_msg)
            finally:
                if group_cooldown:
                    self._upstream_probes.discard(upstream)

        # Fallback to last-known-good cache before raising
        if cache_key and cache_key in self._cache and (accept is None or accept(self._cache[cache_key].data)):
            cached = self._cache.pop(cache_key)
            self._cache[cache_key] = cached
            upstream_prov = self.providers.get(cached.provider_id)
            reason = "; ".join(errors) if errors else "all_providers_disabled_or_cooling_down"
            return DataEnvelope(
                data=cached.data,
                provider_id=f"cache:{cached.provider_id}",
                upstream_id=upstream_prov.upstream_key(capability) if upstream_prov is not None else None,
                fetched_at=cached.fetched_at,
                is_degraded=True,
                degraded_reason=reason,
            )

        reason = "; ".join(errors) if errors else (
            "providers_in_cooldown" if skipped_cooldown else f"no_enabled_provider_for_{capability.value}"
        )
        raise ProviderUnavailableError(reason)

    async def test_provider(self, provider_id: str) -> dict[str, Any]:
        prov = self.providers.get(provider_id)
        if prov is None:
            raise KeyError(f"Unknown provider: {provider_id}")
        cfg = await self.sqlite_store.get_provider_config(provider_id, decrypt=True)
        prov.configure(cfg["config"] if cfg and cfg.get("config") else {})

        results: list[ProviderProbeResult] = []
        for cap in sorted(prov.capabilities, key=lambda c: c.value):
            try:
                res = await asyncio.wait_for(prov.probe(cap), timeout=15)
            except Exception as exc:
                res = ProviderProbeResult(capability=cap, ok=False, latency_ms=0, message=str(exc))
            stat = self._health.setdefault((provider_id, cap.value), _HealthStats())
            stat.last_latency_ms = res.latency_ms
            if res.ok:
                stat.cooldown_until = 0.0
                stat.consecutive_failures = 0
                stat.half_open_in_flight = False
                stat.last_error = ""
            else:
                stat.last_error = res.message
            results.append(res)
        overall_ok = any(r.ok for r in results) if results else False
        ok_latencies = [r.latency_ms for r in results if r.ok]
        all_latencies = [r.latency_ms for r in results]
        avg_latency = int(sum(ok_latencies) / len(ok_latencies)) if ok_latencies else (
            int(sum(all_latencies) / len(all_latencies)) if all_latencies else 0
        )
        ok_msgs = [r.message for r in results if r.ok and r.message]
        err_msgs = [r.message for r in results if not r.ok and r.message]
        summary_msg = (ok_msgs[0] if overall_ok and ok_msgs else (err_msgs[0] if err_msgs else ("连通正常" if overall_ok else "探测失败")))
        return {
            "provider_id": provider_id,
            "ok": overall_ok,
            "latency_ms": avg_latency,
            "message": summary_msg,
            "probes": [r.model_dump() for r in results],
        }

    async def get_provider_statuses(self) -> dict[str, Any]:
        configs = await self.sqlite_store.list_provider_configs(decrypt=False)
        priorities = await self.sqlite_store.get_capability_priorities()
        now_mono = time.monotonic()

        items: list[dict[str, Any]] = []
        for pid, prov in self.providers.items():
            cfg = configs.get(pid)
            enabled = cfg["enabled"] if cfg is not None else prov.default_enabled
            disabled_caps = cfg["disabled_capabilities"] if cfg is not None else []
            cap_stats = [self._health.get((pid, c.value)) for c in prov.capabilities]
            valid_stats = [s for s in cap_stats if s is not None]
            latencies = [s.last_latency_ms for s in valid_stats if s.last_latency_ms is not None]
            in_cooldown = any(s.cooldown_until > now_mono for s in valid_stats)
            upstreams = {}
            for capability in sorted(prov.capabilities, key=lambda item: item.value):
                key = prov.upstream_key(capability)
                stat = self._health.get((pid, capability.value))
                until = max(self._upstream_cooldowns.get(key, 0), stat.cooldown_until if stat else 0)
                in_cooldown = in_cooldown or until > now_mono
                upstreams[capability.value] = {
                    "id": key,
                    "cooldown_until": (datetime.now(SHANGHAI_TZ) + timedelta(seconds=until - now_mono)).isoformat()
                    if until > now_mono else None,
                    "last_error": stat.last_error if stat else "",
                }
            total = sum(s.total_calls for s in valid_stats)
            failed = sum(s.failed_calls for s in valid_stats)
            items.append(
                {
                    "provider_id": pid,
                    "display_name": prov.display_name,
                    "description": prov.description,
                    "is_free": prov.is_free,
                    "requires_token": prov.requires_token,
                    "enabled": enabled,
                    "capabilities": sorted(c.value for c in prov.capabilities),
                    "disabled_capabilities": disabled_caps,
                    "upstreams": upstreams,
                    "config_masked": cfg["config_masked"] if cfg else {},
                    "has_credentials": cfg["has_credentials"] if cfg else False,
                    "health": {
                        "status": "disabled" if not enabled else ("degraded" if in_cooldown else "healthy"),
                        "latency_ms": int(sum(latencies) / len(latencies)) if latencies else None,
                        "success_rate": round((total - failed) / total * 100, 1) if total > 0 else None,
                        "last_error": next((s.last_error for s in valid_stats if s.last_error), ""),
                    },
                }
            )
        return {"providers": items, "priorities": priorities}
