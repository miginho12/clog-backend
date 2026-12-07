"""Redis 장애 시 degraded 모드 검증 (카오스 실험1 후속, 2026-11-30).

실험1(dev Redis 네트워크 차단)에서 확인된 문제:
- liveness 가 rate limiter(Redis 저장소)를 거쳐 500 → kubelet 재시작
- 기동 시 arq create_pool 예외로 앱 전체가 CrashLoop
- /metrics 도 limiter 뒤에 있어 수집 중단(TargetDown)

고친 동작을 실제 앱(lifespan 포함)으로 확인한다. 실제 Redis 는 건드리지 않고,
이 프로세스의 REDIS_PORT 만 닫힌 포트로 바꿔 "연결 거부" 상태를 만든다.
DB 는 실제 로컬 DB 를 쓴다(ready 의 DB ok 판정). DB 장애는 health 모듈의
get_engine 만 닫힌 포트 엔진으로 바꿔 재현한다.

실행:
    uv run python -m scripts.verify_redis_degraded
"""

import os

# app import 전에 설정해야 get_settings(lru_cache)·limiter(모듈 로드 시 생성)에 반영된다
os.environ["REDIS_PORT"] = "1"

import asyncio  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.api.routes import health  # noqa: E402
from app.core.rate_limit import limiter  # noqa: E402
from app.infra.queue import enqueue_or_log  # noqa: E402
from app.main import app  # noqa: E402
from app.worker import _redis_settings  # noqa: E402

GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"
_results: list[bool] = []


def check(name: str, ok: bool) -> None:
    _results.append(ok)
    tag = f"{GREEN}PASS{RESET}" if ok else f"{RED}FAIL{RESET}"
    print(f"  [{tag}] {name}")


def run() -> None:
    # ── 1. 기동: Redis 없이도 lifespan 이 끝까지 돈다 ──
    with TestClient(app, raise_server_exceptions=False) as client:
        check("Redis 없이 앱 기동 성공 (CrashLoop 원인 제거)", True)
        check("기동 후 arq_pool 은 None", app.state.arq_pool is None)

        # ── 2. liveness: limiter 제외 → 한도(기본 100/min)를 넘겨도 항상 200 ──
        codes = {client.get("/health/live").status_code for _ in range(110)}
        check("/health/live 110회 모두 200 (limiter 제외)", codes == {200})

        # ── 3. readiness: DB ok + Redis 실패 → 200 degraded ──
        t0 = time.monotonic()
        r = client.get("/health/ready")
        elapsed = time.monotonic() - t0
        body = r.json()
        check("/health/ready 200 (Pod 를 빼지 않음)", r.status_code == 200)
        check("ready status=degraded", body.get("status") == "degraded")
        deps = body.get("dependencies", {})
        check("dependencies.database=ok", deps.get("database") == "ok")
        check("dependencies.redis 는 error", str(deps.get("redis", "")).startswith("error"))
        check(f"ready 응답이 probe 제한(3s) 안 ({elapsed:.2f}s)", elapsed < 3.0)

        # ── 4. /metrics: limiter 제외 → 수집 유지 + 의존성 게이지(알림 ClogDependencyDown 근거) ──
        r = client.get("/metrics")
        check("/metrics 200", r.status_code == 200)
        check("clog_dependency_up redis=0 노출", 'clog_dependency_up{dependency="redis"} 0.0' in r.text)
        check("clog_dependency_up database=1 노출", 'clog_dependency_up{dependency="database"} 1.0' in r.text)

        # ── 5. 일반 엔드포인트: limiter 가 메모리 저장소로 대체되어 500 이 아님 ──
        codes_list = [client.get("/").status_code for _ in range(101)]
        check("일반 요청 500 없음 (in-memory fallback)", 500 not in codes_list)
        check("limiter 가 저장소 장애를 감지 (_storage_dead)", limiter._storage_dead is True)
        check(
            "메모리 저장소에서도 같은 한도 적용 (101번째 요청 429)",
            codes_list[:100] == [200] * 100 and codes_list[100] == 429,
        )

        # ── 6. DB 장애 → ready 503 (기존 동작 유지) ──
        dead_engine = create_async_engine(
            "postgresql+asyncpg://nobody:nobody@127.0.0.1:1/nodb",
            connect_args={"timeout": 1},
        )
        original_get_engine = health.get_engine
        health.get_engine = lambda: dead_engine
        try:
            r = client.get("/health/ready")
        finally:
            health.get_engine = original_get_engine
        check("DB 장애 시 /health/ready 503", r.status_code == 503)
        check("DB 장애도 게이지에 기록 (503 전에 set)",
              'clog_dependency_up{dependency="database"} 0.0' in client.get("/metrics").text)

    # ── 7. enqueue: 큐 장애 시 예외 없이 False (요청은 성공으로 둔다) ──
    async def _enqueue() -> tuple[bool, float]:
        t = time.monotonic()
        ok = await enqueue_or_log(app, _redis_settings(), "transcode_video", "verify-dummy")
        return ok, time.monotonic() - t

    try:
        ok, took = asyncio.run(_enqueue())
        check("enqueue_or_log 예외 없이 False", ok is False)
        check(f"enqueue 실패가 재시도 없이 빠르게 끝남 ({took:.2f}s < 2s)", took < 2.0)
    except Exception as e:  # noqa: BLE001 — 예외가 나면 그 자체가 FAIL
        check(f"enqueue_or_log 예외 없이 False (예외: {type(e).__name__})", False)


def main() -> int:
    run()
    total = len(_results)
    passed = sum(_results)
    print(f"\n{'─' * 40}")
    if passed == total:
        print(f"{GREEN}ALL PASS{RESET}  ({passed}/{total})  — Redis 연결 거부 시뮬레이션")
        return 0
    print(f"{RED}FAILED{RESET}  ({passed}/{total})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
