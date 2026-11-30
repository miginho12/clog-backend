"""ARQ 작업 큐 연결 (2026-11-30, 카오스 실험1).

기동 시 Redis 가 없으면 create_pool 예외로 앱 전체가 뜨지 못해 CrashLoop 에 빠졌다.
큐는 영상 트랜스코딩 enqueue 에만 쓰이므로 없는 채로 기동하고, 필요할 때 다시 연결한다.
enqueue 가 실패해도 요청은 성공으로 둔다 — 기록은 이미 commit 됐고(재시도 시 중복 생성 위험),
media_status=processing 으로 남은 건은 media-stale-reconcile CronJob 이 failed 처리 + 사용자 알림.
"""

import asyncio
import dataclasses

from arq import ArqRedis, create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI
from redis.exceptions import RedisError

from app.core.logging import get_logger

logger = get_logger(__name__)

_CONNECT_ERRORS = (RedisError, OSError, asyncio.TimeoutError)


async def open_pool_or_none(settings: RedisSettings) -> ArqRedis | None:
    """큐 pool 생성. 실패하면 None (기동을 막지 않는다)."""
    try:
        return await create_pool(settings)
    except _CONNECT_ERRORS as e:
        logger.warning("arq_pool_unavailable", error_type=type(e).__name__)
        return None


async def enqueue_or_log(app: FastAPI, settings: RedisSettings, function: str, *args: str) -> bool:
    """작업 등록. pool 이 없으면 1회 재연결(재시도 없이)을 시도. 실패하면 로그만 남기고 False."""
    pool: ArqRedis | None = getattr(app.state, "arq_pool", None)
    if pool is None:
        # 요청 경로에서 기본 5회×1초 재시도를 기다리지 않도록 재시도 0
        pool = await open_pool_or_none(dataclasses.replace(settings, conn_retries=0))
        if pool is None:
            logger.error("job_enqueue_failed", function=function, reason="pool_unavailable")
            return False
        app.state.arq_pool = pool
    try:
        await pool.enqueue_job(function, *args)
    except _CONNECT_ERRORS as e:
        logger.error("job_enqueue_failed", function=function, error_type=type(e).__name__)
        return False
    return True
