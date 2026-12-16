import asyncio
import gc
import time

import httpx
import pytest
import respx

from app.core.crypto import SecretBox
from app.domain.models import Capability
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.cls_news import ClsNewsProvider
from app.providers.cninfo import CninfoProvider
from app.providers.eastmoney import EastMoneyDirectProvider
from app.providers.router import DataRouter, ProviderUnavailableError
from app.providers.sina import SinaQuoteProvider
from app.providers.tencent import TencentQuoteProvider
from app.storage.sqlite import SQLiteStore


class StubProvider(BaseDataProvider):
    def __init__(self, pid: str, caps: list[Capability], *, fail: bool = False, payload: str = "ok") -> None:
        self.provider_id = pid
        self.display_name = pid
        self.capabilities = set(caps)
        self.fail = fail
        self.payload = payload
        self.calls = 0

    async def fetch_realtime_quotes(self, ts_codes: list[str]):
        self.calls += 1
        if self.fail:
            raise RuntimeError("429 rate limited")
        return [self.payload]

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        return ProviderProbeResult(capability=capability, ok=not self.fail, latency_ms=12, message="ok" if not self.fail else "429")


@pytest.mark.asyncio
async def test_rejected_upstream_alias_is_skipped_and_empty_uses_next_source(tmp_path) -> None:
    cap = Capability.REALTIME_QUOTE
    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()

    class SharedProvider(StubProvider):
        def upstream_key(self, capability):
            return "shared:quotes"

        async def fetch_realtime_quotes(self, ts_codes):
            self.calls += 1
            if self.fail:
                request = httpx.Request("GET", "https://example.test/quotes")
                httpx.Response(429, headers={"Retry-After": "90"}, request=request).raise_for_status()
            return ["shared"]

    class EmptyProvider(StubProvider):
        async def fetch_realtime_quotes(self, ts_codes):
            return []

    providers = [
        SharedProvider("primary", [cap], fail=True), SharedProvider("alias", [cap]),
        EmptyProvider("empty", [cap]), StubProvider("backup", [cap]),
    ]
    try:
        router = DataRouter({p.provider_id: p for p in providers}, store)
        env = await router.fetch(cap, "fetch_realtime_quotes", ["600519.SH"], accept=bool)
        assert env.provider_id == "backup" and env.upstream_id == "backup:realtime_quote"
        assert providers[1].calls == 0
        statuses = await router.get_provider_statuses()
        assert statuses["providers"][1]["upstreams"][cap.value]["cooldown_until"] is not None
        result = await router.fetch(cap, "fetch_realtime_quotes", ["600519.SH"])
        assert result.provider_id == "empty" and result.data == []
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_router_failover_and_circuit_breaker(tmp_path) -> None:
    # Review Focus #1: primary failure triggers 60s cooldown & seamless secondary failover
    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()
    p1 = StubProvider("eastmoney", [Capability.REALTIME_QUOTE], fail=True)
    p2 = StubProvider("tencent", [Capability.REALTIME_QUOTE], fail=False, payload="from_tencent")
    await store.update_capability_priorities(Capability.REALTIME_QUOTE, ["eastmoney", "tencent"])

    router = DataRouter({"eastmoney": p1, "tencent": p2}, store, cooldown_seconds=60)
    env1 = await router.fetch(Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["300308.SZ"])
    assert env1.data == ["from_tencent"] and env1.provider_id == "tencent" and env1.is_degraded is True

    # Second call skips circuit-broken primary
    env2 = await router.fetch(Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["300308.SZ"])
    assert p1.calls == 1 and env2.provider_id == "tencent"
    await store.close()


@pytest.mark.asyncio
async def test_router_returns_cached_degraded_when_disabled(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()
    p1 = StubProvider("eastmoney", [Capability.REALTIME_QUOTE], fail=False, payload="cached_val")
    router = DataRouter({"eastmoney": p1}, store)
    first = await router.fetch(Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["300308.SZ"], cache_key="q:300308")
    assert first.is_degraded is False

    await store.upsert_provider_config("eastmoney", enabled=False)
    second = await router.fetch(Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["300308.SZ"], cache_key="q:300308")
    assert second.data == ["cached_val"] and second.is_degraded is True and second.provider_id == "cache:eastmoney"
    await store.close()


@pytest.mark.asyncio
async def test_router_half_open_single_probe_prevents_stampede(tmp_path) -> None:
    import asyncio

    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()
    gate = asyncio.Event()
    started = asyncio.Event()

    class SlowRecoveringPrimary(BaseDataProvider):
        provider_id = "tencent"
        display_name = "Tencent"
        capabilities = {Capability.REALTIME_QUOTE}

        def __init__(self) -> None:
            self.fail = True
            self.calls = 0

        async def fetch_realtime_quotes(self, ts_codes: list[str]):
            self.calls += 1
            if self.fail:
                raise RuntimeError("429 too many requests")
            started.set()
            await gate.wait()
            return ["recovered_tencent"]

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=not self.fail, latency_ms=5)

    p1 = SlowRecoveringPrimary()
    p2 = StubProvider("sina", [Capability.REALTIME_QUOTE], fail=False, payload="from_sina")
    await store.update_capability_priorities(Capability.REALTIME_QUOTE, ["tencent", "sina"])

    router = DataRouter({"tencent": p1, "sina": p2}, store, cooldown_seconds=1)
    # 1st call fails on p1 and opens circuit
    first = await router.fetch(Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["600519.SH"])
    assert first.provider_id == "sina" and p1.calls == 1

    # Simulate cooldown expiry and recovery
    p1.fail = False
    router._health[("tencent", Capability.REALTIME_QUOTE.value)].cooldown_until = 0.001

    # Fire two concurrent requests after cooldown: only ONE half-open probe should hit p1, the other routes to sina
    t1 = asyncio.create_task(router.fetch(Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["600519.SH"]))
    await started.wait()
    r2 = await router.fetch(Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["600519.SH"])
    assert r2.provider_id == "sina"
    assert p1.calls == 2
    gate.set()
    r1 = await t1
    assert r1.provider_id == "tencent" and r1.is_degraded is False

    # Next call should use fully recovered primary directly
    r3 = await router.fetch(Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["600519.SH"])
    assert r3.provider_id == "tencent" and p1.calls == 3
    await store.close()


@pytest.mark.asyncio
async def test_router_ttl_cache_hit_and_force_refresh_bypass(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()
    p1 = StubProvider("tencent", [Capability.REALTIME_QUOTE], fail=False, payload="v1")
    router = DataRouter({"tencent": p1}, store)
    try:
        env1 = await router.fetch(
            Capability.REALTIME_QUOTE,
            "fetch_realtime_quotes",
            ["600519.SH"],
            cache_key="k1",
            ttl_seconds=30.0,
        )
        assert env1.data == ["v1"]
        assert env1.is_degraded is False
        assert p1.calls == 1

        # Second fetch within TTL hits memory cache without calling provider
        p1.payload = "v2"
        env2 = await router.fetch(
            Capability.REALTIME_QUOTE,
            "fetch_realtime_quotes",
            ["600519.SH"],
            cache_key="k1",
            ttl_seconds=30.0,
        )
        assert env2.data == ["v1"]
        assert env2.is_degraded is False
        assert p1.calls == 1

        # Third fetch with force_refresh=True bypasses cache
        env3 = await router.fetch(
            Capability.REALTIME_QUOTE,
            "fetch_realtime_quotes",
            ["600519.SH"],
            cache_key="k1",
            ttl_seconds=30.0,
            force_refresh=True,
        )
        assert env3.data == ["v2"]
        assert env3.is_degraded is False
        assert p1.calls == 2
    finally:
        await router.aclose()
        await store.close()


@pytest.mark.asyncio
async def test_router_singleflight_coalesces_concurrent_calls_and_isolates_cancellation(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()

    class GatedProvider(BaseDataProvider):
        provider_id = "tencent"
        display_name = "Tencent"
        capabilities = {Capability.REALTIME_QUOTE}

        def __init__(self) -> None:
            self.calls = 0
            self.fail = False
            self.delay = 0.08
            self.payload = "sf_ok"
            self.started: asyncio.Event | None = None
            self.release: asyncio.Event | None = None

        async def fetch_realtime_quotes(self, ts_codes: list[str]):
            self.calls += 1
            if self.started is not None:
                self.started.set()
            if self.release is not None:
                await self.release.wait()
            elif self.delay > 0:
                await asyncio.sleep(self.delay)
            if self.fail:
                raise RuntimeError("upstream error")
            return [self.payload]

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=not self.fail, latency_ms=5)

    prov = GatedProvider()
    router = DataRouter({"tencent": prov}, store, cooldown_seconds=0)
    loop = asyncio.get_running_loop()
    prev_handler = loop.get_exception_handler()
    loop_errors: list[dict] = []
    loop.set_exception_handler(lambda _loop, ctx: loop_errors.append(ctx))

    try:
        # 1) 5 concurrent calls coalesce into 1 upstream call
        results = await asyncio.gather(*[
            router.fetch(
                Capability.REALTIME_QUOTE,
                "fetch_realtime_quotes",
                ["600519.SH"],
                cache_key="sf1",
                ttl_seconds=30.0,
            )
            for _ in range(5)
        ])
        assert prov.calls == 1
        assert all(r.data == ["sf_ok"] and r.is_degraded is False for r in results)
        assert router._inflight == {}

        # 2) Cancel caller 1 mid-flight; caller 2 still succeeds cleanly
        prov.calls = 0
        prov.payload = "sf_cancel_ok"
        prov.started = asyncio.Event()
        prov.release = asyncio.Event()
        t1 = asyncio.create_task(
            router.fetch(
                Capability.REALTIME_QUOTE,
                "fetch_realtime_quotes",
                ["600519.SH"],
                cache_key="sf_cancel",
                ttl_seconds=30.0,
            )
        )
        t2 = asyncio.create_task(
            router.fetch(
                Capability.REALTIME_QUOTE,
                "fetch_realtime_quotes",
                ["600519.SH"],
                cache_key="sf_cancel",
                ttl_seconds=30.0,
            )
        )
        await prov.started.wait()
        t1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t1
        prov.release.set()
        r2 = await t2
        assert r2.data == ["sf_cancel_ok"]
        assert prov.calls == 1
        assert router._inflight == {}

        # 3) Upstream failure propagates to both callers, leaves _inflight empty, and allows retry
        prov.calls = 0
        prov.fail = True
        prov.started = asyncio.Event()
        prov.release = asyncio.Event()
        e1 = asyncio.create_task(
            router.fetch(
                Capability.REALTIME_QUOTE,
                "fetch_realtime_quotes",
                ["600519.SH"],
                cache_key="sf_err",
                ttl_seconds=30.0,
            )
        )
        e2 = asyncio.create_task(
            router.fetch(
                Capability.REALTIME_QUOTE,
                "fetch_realtime_quotes",
                ["600519.SH"],
                cache_key="sf_err",
                ttl_seconds=30.0,
            )
        )
        await prov.started.wait()
        prov.release.set()
        res_err = await asyncio.gather(e1, e2, return_exceptions=True)
        assert all(isinstance(r, ProviderUnavailableError) for r in res_err)
        assert prov.calls == 1
        assert router._inflight == {}

        prov.fail = False
        prov.started = None
        prov.release = None
        prov.delay = 0.0
        prov.payload = "sf_recovered"
        recovered = await router.fetch(
            Capability.REALTIME_QUOTE,
            "fetch_realtime_quotes",
            ["600519.SH"],
            cache_key="sf_err",
            ttl_seconds=30.0,
        )
        assert recovered.data == ["sf_recovered"]
        assert router._inflight == {}

        # 4) Sole waiter cancels before upstream fails -> zero "Task exception was never retrieved"
        prov.fail = True
        prov.started = asyncio.Event()
        prov.release = asyncio.Event()
        orphan = asyncio.create_task(
            router.fetch(
                Capability.REALTIME_QUOTE,
                "fetch_realtime_quotes",
                ["600519.SH"],
                cache_key="sf_orphan_err",
                ttl_seconds=30.0,
            )
        )
        await prov.started.wait()
        orphan.cancel()
        with pytest.raises(asyncio.CancelledError):
            await orphan
        prov.release.set()
        await asyncio.sleep(0.02)
        gc.collect()
        assert router._inflight == {}
        assert loop_errors == []
    finally:
        loop.set_exception_handler(prev_handler)
        await router.aclose()
        await store.close()


@pytest.mark.asyncio
async def test_router_per_attempt_timeout_fails_over_fast(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()

    class SlowProvider(BaseDataProvider):
        provider_id = "slow_a"
        display_name = "SlowA"
        capabilities = {Capability.REALTIME_QUOTE}

        def __init__(self) -> None:
            self.calls = 0

        async def fetch_realtime_quotes(self, ts_codes: list[str]):
            self.calls += 1
            await asyncio.sleep(2.0)
            return ["late_a"]

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=5)

    p_slow = SlowProvider()
    p_fast = StubProvider("fast_b", [Capability.REALTIME_QUOTE], fail=False, payload="fast_b")
    await store.update_capability_priorities(Capability.REALTIME_QUOTE, ["slow_a", "fast_b"])
    router = DataRouter({"slow_a": p_slow, "fast_b": p_fast}, store, cooldown_seconds=60)
    try:
        from app.providers.router import DEFAULT_CAPABILITY_TIMEOUTS

        assert DEFAULT_CAPABILITY_TIMEOUTS[Capability.REALTIME_QUOTE] == 4.0
        assert DEFAULT_CAPABILITY_TIMEOUTS[Capability.INTRADAY_MINUTE] == 3.5
        assert DEFAULT_CAPABILITY_TIMEOUTS[Capability.DRAGON_TIGER] == 5.0

        t0 = time.perf_counter()
        env = await router.fetch(
            Capability.REALTIME_QUOTE,
            "fetch_realtime_quotes",
            ["600519.SH"],
            per_attempt_timeout=0.05,
        )
        elapsed = time.perf_counter() - t0
        assert elapsed < 0.5
        assert env.provider_id == "fast_b"
        assert env.data == ["fast_b"]
        assert env.is_degraded is True
        assert p_slow.calls == 1
        assert router._health[("slow_a", Capability.REALTIME_QUOTE.value)].cooldown_until > time.monotonic()

        # Next call skips slow_a while in cooldown
        env2 = await router.fetch(
            Capability.REALTIME_QUOTE,
            "fetch_realtime_quotes",
            ["600519.SH"],
            per_attempt_timeout=0.05,
        )
        assert env2.provider_id == "fast_b"
        assert p_slow.calls == 1
    finally:
        await router.aclose()
        await store.close()


@pytest.mark.asyncio
async def test_router_ttl_cache_lru_eviction_and_touch(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()
    p1 = StubProvider("tencent", [Capability.REALTIME_QUOTE], fail=False, payload="v")
    router = DataRouter({"tencent": p1}, store)
    try:
        for i in range(512):
            p1.payload = f"v{i}"
            await router.fetch(
                Capability.REALTIME_QUOTE,
                "fetch_realtime_quotes",
                ["600519.SH"],
                cache_key=f"lru:{i}",
                ttl_seconds=60.0,
            )
        assert len(router._cache) == 512

        # Touch lru:0 so lru:1 becomes least-recently-used
        hit0 = await router.fetch(
            Capability.REALTIME_QUOTE,
            "fetch_realtime_quotes",
            ["600519.SH"],
            cache_key="lru:0",
            ttl_seconds=60.0,
        )
        assert hit0.data == ["v0"]

        # Adding 513th key evicts lru:1 while keeping lru:0
        p1.payload = "v512"
        await router.fetch(
            Capability.REALTIME_QUOTE,
            "fetch_realtime_quotes",
            ["600519.SH"],
            cache_key="lru:512",
            ttl_seconds=60.0,
        )
        assert len(router._cache) == 512
        assert "lru:0" in router._cache
        assert "lru:1" not in router._cache
        assert "lru:512" in router._cache
    finally:
        await router.aclose()
        await store.close()


@pytest.mark.asyncio
async def test_hot_providers_reuse_http_client_and_aclose(monkeypatch) -> None:
    with respx.mock as routes:
        routes.get("https://push2.eastmoney.com/api/qt/clist/get").mock(
            return_value=httpx.Response(200, json={"data": {"diff": []}})
        )
        routes.get("https://www.cls.cn/nodeapi/updateTelegraphList?app=CailianpressWeb&os=web&rn=2").mock(
            return_value=httpx.Response(200, json={"data": {"roll_data": []}})
        )
        routes.get("https://www.cninfo.com.cn/new/data/szse_stock.json").mock(
            return_value=httpx.Response(200, json={"stockList": [{"code": "600519", "orgId": "gssh0600519"}]})
        )
        routes.post("https://www.cninfo.com.cn/new/hisAnnouncement/query").mock(
            return_value=httpx.Response(200, json={"announcements": []})
        )
        routes.get("https://zhibo.sina.com.cn/api/zhibo/feed?page=1&page_size=2&zhibo_id=152&type=0").mock(
            return_value=httpx.Response(200, json={"result": {"data": {"feed": {"list": []}}}})
        )
        routes.get("https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=sh600519").mock(
            return_value=httpx.Response(200, json={"data": {"sh600519": {"data": {"data": []}}}})
        )

        em = EastMoneyDirectProvider()
        cls_p = ClsNewsProvider()
        cninfo = CninfoProvider()
        sina = SinaQuoteProvider()
        tencent = TencentQuoteProvider()

        await em.fetch_sectors("INDUSTRY")
        c_em_1 = em._get_http_client()
        await em.fetch_sectors("INDUSTRY")
        assert em._get_http_client() is c_em_1 and not c_em_1.is_closed
        await em.aclose()
        assert c_em_1.is_closed

        await cls_p.fetch_news(limit=2)
        c_cls_1 = cls_p._get_http_client()
        await cls_p.fetch_news(limit=2)
        assert cls_p._get_http_client() is c_cls_1 and not c_cls_1.is_closed
        await cls_p.aclose()
        assert c_cls_1.is_closed

        await cninfo.fetch_stock_announcements("600519.SH", limit=2)
        c_cn_1 = cninfo._get_http_client()
        await cninfo.fetch_stock_announcements("600519.SH", limit=2)
        assert cninfo._get_http_client() is c_cn_1 and not c_cn_1.is_closed
        await cninfo.aclose()
        assert c_cn_1.is_closed

        await sina.fetch_news(limit=2)
        c_sn_1 = sina._get_http_client()
        await sina.fetch_news(limit=2)
        assert sina._get_http_client() is c_sn_1 and not c_sn_1.is_closed
        await sina.aclose()
        assert c_sn_1.is_closed

        await tencent.fetch_intraday_minutes("600519.SH")
        c_tc_1 = tencent._get_http_client()
        await tencent.fetch_intraday_minutes("600519.SH")
        assert tencent._get_http_client() is c_tc_1 and not c_tc_1.is_closed
        await tencent.aclose()
        assert c_tc_1.is_closed

    # Monkeypatched minimal httpx.AsyncClient compatibility (no is_closed/aclose attrs)
    class MinimalResponse:
        def __init__(self, payload: dict) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._payload

    class MinimalAsyncClient:
        created = 0

        def __init__(self, **kwargs) -> None:
            MinimalAsyncClient.created += 1

        async def get(self, url: str, **kwargs) -> MinimalResponse:
            return MinimalResponse({"data": {"roll_data": []}})

    monkeypatch.setattr(httpx, "AsyncClient", MinimalAsyncClient)
    cls_mp = ClsNewsProvider()
    assert await cls_mp.fetch_news(limit=2) == []
    assert await cls_mp.fetch_news(limit=2) == []
    assert MinimalAsyncClient.created == 1
    await cls_mp.aclose()


@pytest.mark.asyncio
async def test_router_per_attempt_timeout_zero_disables_default_and_handles_negative(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.providers.router as router_mod

    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()

    class SlowQuoteProvider(BaseDataProvider):
        provider_id = "tencent"
        display_name = "Tencent"
        capabilities = {Capability.REALTIME_QUOTE}

        def __init__(self, delay: float) -> None:
            self.delay = delay
            self.calls = 0

        async def fetch_realtime_quotes(self, ts_codes: list[str]):
            self.calls += 1
            await asyncio.sleep(self.delay)
            return ["ok"]

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=5)

    monkeypatch.setitem(router_mod.DEFAULT_CAPABILITY_TIMEOUTS, Capability.REALTIME_QUOTE, 0.05)
    prov = SlowQuoteProvider(delay=0.12)
    router = DataRouter({"tencent": prov}, store, cooldown_seconds=60)
    try:
        # Unbounded explicit per_attempt_timeout=0 and <=0 bypass DEFAULT_CAPABILITY_TIMEOUTS without tripping cooldown
        env_zero = await router.fetch(
            Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["600519.SH"], per_attempt_timeout=0
        )
        assert env_zero.data == ["ok"]
        env_neg = await router.fetch(
            Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["600519.SH"], per_attempt_timeout=-1
        )
        assert env_neg.data == ["ok"]

        # Verify wait_for is NOT invoked with timeout<=0 (timeout resolved to None)
        wait_for_timeouts: list[float | None] = []
        orig_wait_for = asyncio.wait_for

        async def _spy_wait_for(aw, timeout=None, *args, **kwargs):
            wait_for_timeouts.append(timeout)
            return await orig_wait_for(aw, timeout=timeout, *args, **kwargs)

        monkeypatch.setattr(router_mod.asyncio, "wait_for", _spy_wait_for)
        env_spy = await router.fetch(
            Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["600519.SH"], per_attempt_timeout=0
        )
        assert env_spy.data == ["ok"]
        assert wait_for_timeouts == []

        # Default (per_attempt_timeout=None) still honors DEFAULT_CAPABILITY_TIMEOUTS
        with pytest.raises(ProviderUnavailableError, match="timeout after 0.05s"):
            await router.fetch(Capability.REALTIME_QUOTE, "fetch_realtime_quotes", ["600519.SH"])
    finally:
        await router.aclose()
        await store.close()

