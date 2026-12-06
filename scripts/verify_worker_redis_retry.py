"""워커 Redis 재시도 검증 (카오스 실험1 남은 약점, 2026-12-06).

실험1에서 워커는 Redis 가 끊기자 종료 → 재기동도 10초 안에 실패 → CrashLoopBackOff 로
재시작 6회, Redis 회복 후에도 수 분 늦게 복귀했다. 워커 전용 설정(_worker_redis_settings)이
장애 동안 프로세스 안에서 기다렸다가 회복 즉시 이어가는지 확인한다.

실제 Redis 는 건드리지 않는다. 이 프로세스 안에 TCP 프록시를 띄워 그 뒤에 실제 Redis 를 두고,
프록시를 닫았다가(기존 연결 끊김 + 새 연결 거부) 다시 여는 것으로 장애를 만든다.
읽기 명령(ping, 존재하지 않는 키 조회)만 쓰므로 Redis 에 아무것도 남지 않는다.

실행:
    uv run python -m scripts.verify_worker_redis_retry
"""

import asyncio
import sys
import time

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from redis.exceptions import ConnectionError as RedisConnectionError

from app.worker import WorkerSettings, _redis_settings, _worker_redis_settings

GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"
_results: list[bool] = []

OUTAGE_S = 12  # arq 기본 기동 재시도(5회 x (1초 타임아웃 + 1초 대기) ≈ 10초)보다 길게
PROBE_KEY = "verify:worker-redis-retry:none"  # 존재하지 않는 키 — 조회만 한다


def check(name: str, ok: bool) -> None:
    _results.append(ok)
    tag = f"{GREEN}PASS{RESET}" if ok else f"{RED}FAIL{RESET}"
    print(f"  [{tag}] {name}")


class Proxy:
    """127.0.0.1:<port> → 실제 Redis. stop() 은 기존 연결도 끊는다."""

    def __init__(self, target_host: str, target_port: int) -> None:
        self.target = (target_host, target_port)
        self.port = 0
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        # 연결을 먼저 끊는다 — 3.12+ 의 wait_closed() 는 열린 연결이 모두 닫힐 때까지 기다린다
        for w in list(self._writers):
            w.transport.abort()
        self._writers.clear()
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle(self, cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
        try:
            ur, uw = await asyncio.open_connection(*self.target)
        except OSError:
            cw.transport.abort()
            return
        self._writers.update((cw, uw))

        async def pipe(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            try:
                while data := await r.read(65536):
                    w.write(data)
                    await w.drain()
            except (ConnectionError, OSError):
                pass
            finally:
                w.transport.abort()

        await asyncio.gather(pipe(cr, uw), pipe(ur, cw))


def via(proxy: Proxy, s: RedisSettings) -> RedisSettings:
    s.host, s.port = "127.0.0.1", proxy.port
    return s


async def restart_after(proxy: Proxy, delay: float) -> None:
    await asyncio.sleep(delay)
    await proxy.start()


async def connect(s: RedisSettings) -> tuple[ArqRedis | None, float, str]:
    t0 = time.monotonic()
    try:
        pool = await create_pool(s)
        return pool, time.monotonic() - t0, ""
    except Exception as e:  # noqa: BLE001 — 실패 유형을 결과로 보고한다
        return None, time.monotonic() - t0, type(e).__name__


async def run() -> None:
    base = _redis_settings()
    worker = _worker_redis_settings()

    # ── 1. 설정: 워커만 오래 기다리고, API 는 빨리 실패한다 ──
    check("WorkerSettings 가 워커 전용 설정을 쓴다",
          WorkerSettings.redis_settings.conn_retries == worker.conn_retries
          and WorkerSettings.redis_settings.retry is not None)
    check("API 설정은 arq 기본값 그대로 (기동·요청이 Redis 장애에 막히지 않음)",
          base.conn_retries == 5 and base.retry is None)

    proxy = Proxy(str(base.host), base.port)
    await proxy.start()

    # ── 2. 기동: Redis 가 OUTAGE_S 동안 없을 때 ──
    await proxy.stop()
    restart = asyncio.create_task(restart_after(proxy, OUTAGE_S))
    (wpool, wt, _), (apool, at, aerr) = await asyncio.gather(
        connect(via(proxy, _worker_redis_settings())),
        connect(via(proxy, _redis_settings())),
    )
    await restart
    check(f"기동: 기본 설정은 {OUTAGE_S}초 장애를 못 버티고 실패 ({aerr}, {at:.1f}초) — 실험1의 종료 원인",
          apool is None)
    check(f"기동: 워커 설정은 기다렸다가 회복 후 연결 ({wt:.1f}초)",
          wpool is not None and OUTAGE_S <= wt < OUTAGE_S + 5)
    if apool is not None:
        await apool.aclose()
    if wpool is None:
        await proxy.stop()
        return

    # ── 3. 실행 중: 연결된 상태에서 끊겼다가 OUTAGE_S 뒤 회복 ──
    bpool = await create_pool(via(proxy, _redis_settings()))
    await wpool.ping()
    await bpool.ping()
    await proxy.stop()
    try:
        await bpool.zrangebyscore(PROBE_KEY, min=float("-inf"), max=float("inf"))
        berr = ""
    except RedisConnectionError as e:
        berr = type(e).__name__
    check(f"실행 중: 기본 설정은 첫 명령에서 바로 예외 ({berr or '예외 없음'}) — arq 메인 루프가 종료되는 경로",
          berr != "")

    await proxy.start()
    # 두 경로 모두 확인한다 (redis-py 5.3 은 경로마다 재시도 처리가 다르다):
    # - idle: 연결이 끊긴 걸 다음 명령 전에 알아챔 → 풀이 연결을 꺼낼 때 재연결(ensure_connection).
    #   0.5초마다 큐를 조회하는 워커가 장애 중 주로 타는 경로
    # - in-flight: 명령을 보낸 직후에 끊김 → 명령 재시도
    for path, settle in (("idle", 1.0), ("in-flight", 0.0)):
        await wpool.ping()
        await proxy.stop()
        await asyncio.sleep(settle)
        restart = asyncio.create_task(restart_after(proxy, OUTAGE_S))
        t0 = time.monotonic()
        try:
            # arq 메인 루프가 매번 호출하는 명령과 같은 종류
            got = await wpool.zrangebyscore(PROBE_KEY, min=float("-inf"), max=float("inf"))
            werr = ""
        except Exception as e:  # noqa: BLE001
            got, werr = None, type(e).__name__
        t = time.monotonic() - t0
        await restart
        check(f"실행 중({path}): 워커 설정은 예외 없이 기다렸다가 회복 후 결과 반환 ({werr or 'ok'}, {t:.1f}초)",
              got == [] and OUTAGE_S - 1 <= t < OUTAGE_S + 12)

    await wpool.aclose()
    await bpool.aclose()
    await proxy.stop()


def main() -> None:
    print("워커 Redis 재시도 검증")
    asyncio.run(run())
    n, ok = len(_results), sum(_results)
    print(f"\n{'ALL PASS' if ok == n else 'FAIL'} ({ok}/{n})")
    sys.exit(0 if ok == n else 1)


if __name__ == "__main__":
    main()
