"""Health check 엔드포인트."""

import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import get_settings
from app.core.metrics import DEPENDENCY_UP
from app.core.rate_limit import exempt
from app.infra.db.engine import get_engine
from app.infra.redis import get_redis

router = APIRouter(prefix="/health", tags=["health"])


def _consume_result(task: asyncio.Future[None]) -> None:
    """백그라운드로 정리되는 DB 확인 작업의 예외를 회수 ("exception was never retrieved" 경고 방지)."""
    if not task.cancelled():
        task.exception()


class HealthLiveResponse(BaseModel):
    status: str
    app: str
    version: str
    environment: str
    timestamp: datetime


class HealthReadyResponse(BaseModel):
    status: str
    app: str
    version: str
    environment: str
    timestamp: datetime
    dependencies: dict[str, str]


@router.get(
    "/live",
    response_model=HealthLiveResponse,
    summary="Liveness probe",
)
@exempt
async def health_live(request: Request) -> HealthLiveResponse:
    """프로세스 동작 여부 — 외부 의존성을 일절 보지 않는다.

    2026-11-30 (카오스 실험1): rate limiter(Redis 저장소)를 거치면 Redis 장애가
    liveness 500 → kubelet 재시작으로 번졌다. 그래서 limiter 에서 제외한다.
    """
    settings = get_settings()
    return HealthLiveResponse(
        status="alive",
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(UTC),
    )


@router.get(
    "/ready",
    response_model=HealthReadyResponse,
    summary="Readiness probe",
)
@exempt
async def health_ready(request: Request) -> HealthReadyResponse:
    """트래픽을 받아도 되는지 — DB 만 필수, Redis 는 degraded 로 표시.

    2026-11-30 (카오스 실험1): Redis 는 로그인·토큰 갱신·업로드 큐에만 필요하고
    피드·프로필 조회는 JWT 만으로 동작한다. 모든 Pod 가 같은 Redis 를 쓰므로
    Redis 장애 시 Pod 를 빼도 넘겨받을 Pod 가 없다 → 빼지 않고 부분 기능으로 버틴다.
    DB 가 죽으면 503 (기존과 동일). limiter 는 liveness 와 같은 이유로 제외.
    """
    settings = get_settings()
    dependencies: dict[str, str] = {}

    async def _select_one() -> None:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def _check_db() -> None:
        try:
            # 2026-12-08: 응답 없는 DB(패킷 DROP)에서는 새 연결(asyncpg 기본 60초)·풀 연결(TCP 재전송 한도)
            # 모두 probe 제한(3초)을 훌쩍 넘겨 끝나지 않아 게이지가 마지막 값 1 로 남았다 → 알림 0.
            # Redis 와 병렬이라 상한 2초면 probe 안에 끝난다 (scripts/verify_ready_db_timeout.py)
            # wait_for 가 아니라 wait: wait_for 는 취소 후 정리(응답 없는 연결의 반납·종료)까지 기다려
            # 검증에서 4초가 걸렸다 → 기한은 결과에만 걸고, 취소된 작업의 정리는 백그라운드로 둔다
            task = asyncio.ensure_future(_select_one())
            done, _ = await asyncio.wait({task}, timeout=2.0)
            if not done:
                task.cancel()
                task.add_done_callback(_consume_result)
                raise TimeoutError("database check exceeded 2s")
            task.result()
            dependencies["database"] = "ok"
        except Exception as e:
            dependencies["database"] = f"error: {type(e).__name__}"

    async def _check_redis() -> None:
        try:
            redis = get_redis()
            # 응답 없는 Redis(패킷 DROP)에서도 probe 제한(3초) 안에 끝나도록 상한 1초
            await asyncio.wait_for(redis.ping(), timeout=1.0)
            dependencies["redis"] = "ok"
        except Exception as e:
            dependencies["redis"] = f"error: {type(e).__name__}"

    await asyncio.gather(_check_db(), _check_redis())
    # 503 을 던지기 전에 기록한다 (DB 장애도 지표에 남도록)
    for name in ("database", "redis"):
        DEPENDENCY_UP.labels(dependency=name).set(1 if dependencies.get(name) == "ok" else 0)

    if dependencies.get("database") != "ok":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "not_ready",
                "dependencies": dependencies,
            },
        )

    return HealthReadyResponse(
        status="ready" if dependencies.get("redis") == "ok" else "degraded",
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(UTC),
        dependencies=dependencies,
    )
