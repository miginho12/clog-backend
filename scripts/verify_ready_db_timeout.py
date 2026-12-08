"""응답 없는 DB 에서도 /health/ready 가 probe 제한(3초) 안에 끝나고 게이지를 0 으로 남기는지 검증 (2026-12-08).

배경: ClogDependencyDown(clog_dependency_up == 0, 2분) 은 readiness 결과를 쓴다. DB 확인에 상한이
없으면 패킷이 조용히 버려지는 장애(NetworkPolicy 차단 등)에서 확인이 끝나지 않아 게이지가 마지막 값
1 로 남고 알림이 오지 않았다 (연결 거부는 즉시 실패라 기존 verify_redis_degraded 6번으로 충분).

실제 로컬 DB 앞에 이 프로세스 안의 TCP 프록시를 두고, 프록시가 "연결은 유지하되 아무것도 전달하지
않는" 상태로 바꿔 DROP 을 흉내 낸다. 실제 DB 는 건드리지 않는다.

실행:
    uv run python -m scripts.verify_ready_db_timeout
"""

import asyncio
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.api.routes import health
from app.core.config import get_settings
from app.main import app

GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"
_results: list[bool] = []

PROBE_TIMEOUT_S = 3.0  # values.yaml readinessProbe.timeoutSeconds
PROBE_PERIOD_S = 10.0  # values.yaml readinessProbe.periodSeconds
WATCHDOG_S = 10.0  # 수정 전 코드처럼 끝나지 않는 경우 FAIL 처리용


def check(name: str, ok: bool) -> None:
    _results.append(ok)
    mark = f"{GREEN}PASS{RESET}" if ok else f"{RED}FAIL{RESET}"
    print(f"  [{mark}] {name}")


class SilentProxy:
    """127.0.0.1:임의포트 → 실제 DB. silent=True 면 받은 바이트를 버리고 새 연결에도 응답하지 않는다."""

    def __init__(self, target_host: str, target_port: int) -> None:
        self.target = (target_host, target_port)
        self.silent = False
        self.loop = asyncio.new_event_loop()
        self.port = 0
        self._writers: list[asyncio.StreamWriter] = []
        started = threading.Event()

        def _run() -> None:
            asyncio.set_event_loop(self.loop)
            server = self.loop.run_until_complete(asyncio.start_server(self._handle, "127.0.0.1", 0))
            self.port = server.sockets[0].getsockname()[1]
            started.set()
            self.loop.run_forever()

        threading.Thread(target=_run, daemon=True).start()
        started.wait(5)

    async def _pipe(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            while data := await r.read(65536):
                if self.silent:
                    continue
                w.write(data)
                await w.drain()
        except Exception:  # noqa: BLE001 — 연결 끊김은 정상 종료로 본다
            pass

    async def _handle(self, cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
        self._writers.append(cw)
        if self.silent:
            return  # 연결은 받아 두고 아무 응답도 하지 않음
        ur, uw = await asyncio.open_connection(*self.target)
        self._writers.append(uw)
        asyncio.ensure_future(self._pipe(cr, uw))
        asyncio.ensure_future(self._pipe(ur, cw))

    def close(self) -> None:
        def _abort() -> None:
            for w in self._writers:
                w.transport.abort()
            self.loop.stop()

        self.loop.call_soon_threadsafe(_abort)


def engine_via(port: int) -> AsyncEngine:
    s = get_settings()
    url = s.database_url.replace(f"@{s.db_host}:{s.db_port}/", f"@127.0.0.1:{port}/")
    # 풀 크기는 실제 설정(dev·prod 5+5)과 같게 — 취소된 확인의 정리가 슬롯을 잡는 영향까지 보려고
    return create_async_engine(
        url, pool_size=s.db_pool_size, max_overflow=s.db_pool_max_overflow,
        pool_timeout=s.db_pool_timeout, pool_pre_ping=True,
    )


def timed_ready(client: TestClient, pool: ThreadPoolExecutor) -> tuple[Any, float]:
    """/health/ready 를 감시 시간 안에서 호출. 끝나지 않으면 (None, WATCHDOG_S)."""
    t = time.monotonic()
    fut = pool.submit(client.get, "/health/ready")
    try:
        r = fut.result(timeout=WATCHDOG_S)
    except FutureTimeout:
        return None, WATCHDOG_S
    return r, time.monotonic() - t


def gauge(client: TestClient) -> str:
    for line in client.get("/metrics").text.splitlines():
        if line.startswith('clog_dependency_up{dependency="database"}'):
            return line.split()[-1]
    return "missing"


def run() -> None:
    s = get_settings()
    proxy = SilentProxy(s.db_host, s.db_port)
    pool = ThreadPoolExecutor(max_workers=4)
    original_get_engine = health.get_engine

    with TestClient(app) as client:
        # ── 1. 풀 연결: 정상으로 풀을 채운 뒤 응답 중단 ──
        print("1. 풀에 있던 연결이 응답을 멈춤")
        pooled = engine_via(proxy.port)
        health.get_engine = lambda: pooled
        try:
            r, took = timed_ready(client, pool)
            check("프록시 경유 정상: ready 200, database=1",
                  r is not None and r.status_code == 200 and gauge(client) == "1.0")

            proxy.silent = True
            r, took = timed_ready(client, pool)
            check(f"응답 없는 DB: probe 제한 안에 끝남 ({took:.1f}s < {PROBE_TIMEOUT_S:.0f}s)",
                  r is not None and took < PROBE_TIMEOUT_S)
            check("응답 없는 DB: ready 503", r is not None and r.status_code == 503)
            check("응답 없는 DB: 게이지 database=0", gauge(client) == "0.0")

            # 장애가 길어져도 매 확인이 2초대에 끝나는지 (취소된 작업이 풀 슬롯을 잡아 고갈되지 않는지)
            n = s.db_pool_size + s.db_pool_max_overflow + 2
            times = [timed_ready(client, pool) for _ in range(n)]
            worst = max(t for _, t in times)
            check(f"연속 {n}회(풀 크기 초과) 모두 503, 최장 {worst:.1f}s < {PROBE_TIMEOUT_S:.0f}s",
                  all(r is not None and r.status_code == 503 for r, _ in times) and worst < PROBE_TIMEOUT_S)

            # ── 2. 회복: 끊겼던 연결이 풀에 남아 다음 확인을 망치지 않는지 ──
            print("2. DB 회복")
            proxy.silent = False
            # kubelet 은 10초마다 확인 → 한 주기 안에 200 이면 회복으로 본다
            t0 = time.monotonic()
            r = None
            while time.monotonic() - t0 < PROBE_PERIOD_S:
                r, _ = timed_ready(client, pool)
                if r is not None and r.status_code == 200:
                    break
                time.sleep(0.5)
            took = time.monotonic() - t0
            check(f"회복 후 한 probe 주기 안에 ready 200 ({took:.1f}s < {PROBE_PERIOD_S:.0f}s)",
                  r is not None and r.status_code == 200)
            check("회복 후 게이지 database=1", gauge(client) == "1.0")
        finally:
            health.get_engine = original_get_engine

        # ── 3. 새 연결: 처음부터 응답 없는 DB ──
        print("3. 응답 없는 DB 에 새 연결")
        proxy.silent = True
        fresh = engine_via(proxy.port)
        health.get_engine = lambda: fresh
        try:
            r, took = timed_ready(client, pool)
            check(f"probe 제한 안에 끝남 ({took:.1f}s < {PROBE_TIMEOUT_S:.0f}s)",
                  r is not None and took < PROBE_TIMEOUT_S)
            check("ready 503 + 게이지 database=0",
                  r is not None and r.status_code == 503 and gauge(client) == "0.0")
        finally:
            health.get_engine = original_get_engine
            proxy.silent = False

    proxy.close()
    pool.shutdown(wait=False, cancel_futures=True)


def main() -> int:
    run()
    total = len(_results)
    passed = sum(_results)
    print(f"\n{'─' * 40}")
    if passed == total:
        print(f"{GREEN}ALL PASS{RESET}  ({passed}/{total})  — 응답 없는 DB(DROP) 시뮬레이션")
        return 0
    print(f"{RED}FAILED{RESET}  ({passed}/{total})")
    return 1


if __name__ == "__main__":
    # 수정 전 코드에서는 끝나지 않은 요청 스레드가 남아 정상 종료를 막는다 → 즉시 종료
    code = main()
    sys.stdout.flush()  # os._exit 는 버퍼를 비우지 않는다
    sys.stderr.flush()
    os._exit(code)
