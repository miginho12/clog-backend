"""ARQ 워커 — 영상 트랜스코딩 백그라운드 처리.

실행: arq app.worker.WorkerSettings

구조:
- startup: DB 엔진 초기화
- transcode_video: 큐에서 꺼내 실행하는 태스크 (log_id 받아 압축)
- 태스크마다 새 DB 세션 + 서비스 조립
"""

import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import structlog
from arq.connections import RedisSettings
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError

# 전체 ORM 모델 로드 — FK 참조(notifications→comments 등) 해결을 위해
# 모든 테이블이 SQLAlchemy 레지스트리에 등록되어야 함 (API 의 main.py 와 동일)
import app.infra.db.models  # noqa: F401
from app.core.config import get_settings
from app.domain.climbing.repository import ClimbingRepository
from app.domain.media.service import MediaService
from app.domain.media.transcode_service import TranscodeService
from app.domain.notifications.repository import NotificationRepository
from app.domain.notifications.service import NotificationService
from app.infra.db import get_sessionmaker
from app.infra.db.engine import close_engine, init_engine

logger = structlog.get_logger()


async def transcode_video(ctx: dict[str, Any], log_id: str) -> None:
    """영상 트랜스코딩 태스크 (ARQ 가 큐에서 꺼내 실행)."""
    settings = get_settings()
    sm = get_sessionmaker()
    logger.info("worker_transcode_received", log_id=log_id)
    async with sm() as session:
        media = MediaService(settings, internal=True)
        climbing_repo = ClimbingRepository(session)
        notification_service = NotificationService(
            session, NotificationRepository(session)
        )
        service = TranscodeService(
            settings, media, climbing_repo, notification_service
        )
        await service.transcode(uuid.UUID(log_id))


async def on_startup(ctx: dict[str, Any]) -> None:
    init_engine()
    logger.info("worker_started")


async def on_shutdown(ctx: dict[str, Any]) -> None:
    await close_engine()
    logger.info("worker_stopped")


def _redis_settings() -> RedisSettings:
    s = get_settings()
    return RedisSettings(
        host=s.redis_host,
        port=s.redis_port,
        password=s.redis_password or None,
        database=s.arq_redis_db,
    )


T = TypeVar("T")


class _LoggingRetry(Retry):
    """재시도 경과를 로그로 남기는 Retry (2026-12-08).

    재실험2(12-06)에서 워커가 장애 6.5분 동안 로그 한 줄 없이 기다리다 회복 2초 뒤 종료해,
    재시도 한도를 다 썼는지 로그로 증명할 수 없었다. redis-py 의 재시도 루프는 그대로 쓰고
    실패마다 불리는 fail 콜백만 감싼다(루프를 복사하지 않아 redis-py 내부 변경에 덜 묶인다).
    - worker_redis_retrying (warning): 첫 실패, 이후 5회마다 — 30회 한도면 장애당 약 7줄
    - worker_redis_recovered (info) / worker_redis_retry_exhausted (error): 시도 수·기다린 초
    연결마다 deepcopy 되지만 상태는 호출별 지역 변수라 연결·호출이 겹쳐도 섞이지 않는다.
    """

    async def call_with_retry(
        self, do: Callable[[], Awaitable[T]], fail: Callable[[RedisError], Any]
    ) -> T:
        failures = 0
        started = 0.0

        async def logged_fail(error: RedisError) -> None:
            nonlocal failures, started
            failures += 1
            if failures == 1:
                started = time.monotonic()
            if failures == 1 or failures % 5 == 0:
                logger.warning(
                    "worker_redis_retrying",
                    attempt=failures,
                    max_retries=self._retries,
                    error=f"{type(error).__name__}: {error}",
                )
            await fail(error)

        try:
            result = await super().call_with_retry(do, logged_fail)
        except Exception as e:
            if failures:
                logger.error(
                    "worker_redis_retry_exhausted",
                    attempts=failures,
                    waited_s=round(time.monotonic() - started, 1),
                    error=f"{type(e).__name__}: {e}",
                )
            raise
        if failures:
            logger.info(
                "worker_redis_recovered",
                attempts=failures,
                waited_s=round(time.monotonic() - started, 1),
            )
        return result


def _worker_redis_settings() -> RedisSettings:
    """워커 전용: Redis 장애 동안 죽지 않고 기다렸다가 회복되면 바로 이어서 처리한다.

    카오스 실험1(2026-11-29): arq 기본값(기동 5회x1초 재시도, 실행 중 재시도 없음)이라
    Redis 가 끊기면 워커가 종료 → 재기동도 10초 안에 실패 → CrashLoopBackOff(최대 5분 대기)로
    재시작 6회, Redis 회복 후에도 수 분 늦게 복귀했다.
    API 는 빨리 실패해야 하므로(degraded 기동·요청 지연 방지) _redis_settings() 를 그대로 쓴다.
    """
    s = _redis_settings()
    # 실행 중: 연결 오류는 0.5→1→…→10초 간격으로 30회(약 4~5분) 재시도하고, Redis 가 돌아오면
    # 10초 안에 이어간다. 명령 도중 끊긴 경우는 명령 재시도 안에서 재연결 재시도가 겹쳐 최악 약 2시간까지
    # 기다린 뒤 종료(→ 재기동, 아래 기동 설정). 즉 워커는 사실상 Redis 회복을 기다린다 — 큐 없이는
    # 할 일이 없으므로 의도한 동작이고, 장애 탐지는 재시작 횟수가 아니라 Redis/ready 알림으로 한다.
    # OSError 포함 근거: 풀에서 연결을 꺼낼 때 끊김을 알아채면(ensure_connection) redis-py 5.3 은
    # 명령 재시도 밖에서 connect() 를 부르고, 그 안의 재시도는 연결 거부(OSError)를 대상에 넣지 않아
    # 즉시 예외가 난다. 0.5초마다 큐를 조회하는 워커는 장애 중 대부분 이 경로를 탄다
    # (scripts/verify_worker_redis_retry.py 에서 재현·확인).
    s.retry = _LoggingRetry(
        ExponentialBackoff(cap=10, base=0.5),
        retries=30,
        # 타입 선언은 RedisError 만 받지만 구현은 isinstance 비교라 OSError 도 동작(검증 스크립트 idle 경로)
        supported_errors=(RedisConnectionError, RedisTimeoutError, OSError),  # type: ignore[arg-type]
    )
    s.retry_on_error = [RedisConnectionError, RedisTimeoutError]
    # 기동: 위 재시도가 arq create_pool 의 ping 안에서도 돌아 시도 1번이 약 4~5분을 기다린다.
    # arq 재시도는 1회만(그 사이 경고 로그 1줄) → 최악 약 9분 뒤 종료. 크게 잡으면 곱으로 몇 시간이 된다.
    s.conn_retries = 1
    return s


class WorkerSettings:
    """ARQ 워커 설정 (arq app.worker.WorkerSettings 로 실행)."""

    functions = [transcode_video]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = _worker_redis_settings()
    max_jobs = get_settings().transcode_max_jobs
    job_timeout = get_settings().transcode_timeout + 120
    max_tries = 2
