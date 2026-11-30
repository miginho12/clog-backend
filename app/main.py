"""FastAPI 애플리케이션 엔트리포인트."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi.middleware import SlowAPIMiddleware

from app.api.exception_handlers import register_exception_handlers
from app.api.routes import (
    auth,
    climbing,
    comment_likes,
    comments,
    csp,
    follows,
    grade,
    gym_grade_systems,
    health,
    likes,
    media,
    notifications,
    users,
)
from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.core.metrics import PrometheusMiddleware, metrics
from app.core.rate_limit import exempt, limiter
from app.infra.db.engine import close_engine, init_engine
from app.infra.queue import open_pool_or_none
from app.infra.redis import close_redis, init_redis
from app.worker import _redis_settings

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """앱 시작/종료 시 리소스 관리."""
    settings = get_settings()
    setup_logging()

    logger.info(
        "app_starting",
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        simulation_login_enabled=settings.is_simulation_login_enabled,
        cors_origins=settings.cors_origins,
    )

    # 리소스 초기화
    init_engine()
    init_redis()

    # httpx (카카오 OAuth)
    httpx_client = httpx.AsyncClient(timeout=10.0)
    app.state.http_client = httpx_client
    # ARQ 작업 큐 pool (영상 트랜스코딩 enqueue 용)
    # 2026-11-30 (카오스 실험1): Redis 가 없으면 None 으로 기동 — 예외로 앱 전체가
    # 뜨지 못해 CrashLoop 이 되던 문제. enqueue 시 app.infra.queue 가 재연결한다.
    app.state.arq_pool = await open_pool_or_none(_redis_settings())

    logger.info("app_started")

    yield

    logger.info("app_shutting_down")
    if app.state.arq_pool is not None:
        await app.state.arq_pool.aclose()
    await httpx_client.aclose()
    await close_redis()
    await close_engine()
    logger.info("app_shutdown_complete")


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        # prod에서는 API 스키마/문서 비공개 (정찰 공격 표면 축소)
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    # ── Rate Limiter (Day 14 ⭐) ──
    # slowapi 의 limiter 인스턴스를 앱 state 에 등록
    # SlowAPIMiddleware 가 자동으로 각 요청 검사
    app.state.limiter = limiter
    app.add_middleware(SlowAPIMiddleware)

    # ⭐ Day 15: Prometheus metrics (L1 B: starlette-prometheus → app.core.metrics, ADR-093)
    app.add_middleware(PrometheusMiddleware)
    # limiter 제외: Redis 장애 중에도 메트릭 수집이 끊기지 않게 (2026-11-30, 카오스 실험1)
    app.add_route("/metrics", exempt(metrics))

    # ── CORS (Day 14 ⭐ 강화) ──
    # 명시된 origin 만 허용 (Day 13 까지 allow_origins=["*"] 였다면 강화)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        max_age=600,  # preflight 캐시 10분
    )

    # ── 예외 핸들러 ──
    register_exception_handlers(app)

    # ── 라우터 ──
    app.include_router(health.router)
    app.include_router(csp.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(climbing.router)
    app.include_router(grade.router)
    app.include_router(grade.stats_router)
    app.include_router(gym_grade_systems.router)
    app.include_router(media.router)
    app.include_router(likes.router)
    app.include_router(follows.router)
    app.include_router(comments.router)
    app.include_router(comment_likes.router)
    app.include_router(notifications.router)

    # ── 루트 ──
    @app.get("/", tags=["root"])
    async def root() -> dict[str, str]:
        return {
            "message": "Hello, Clog! 🧗",
            "app": settings.app_name,
            "version": settings.app_version,
            "environment": settings.environment,
            "docs": "/docs",
        }

    return app


app = create_app()
