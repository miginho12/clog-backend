"""Rate limiting 인프라.

slowapi (https://github.com/laurentS/slowapi) 를 사용:
- FastAPI 친화 (Limiter 데코레이터)
- Redis 백엔드 (멀티 Pod 환경 일관)
- IP 기반 + 인증 기반 키 가능

[정책 (엔드포인트별 차등)]
- /health/*, /metrics : 제외 (limiter.exempt — Redis 장애가 probe·수집으로 번지지 않게, 2026-11-30)
- /auth/kakao/login   : 10/minute    (CSRF + 부하 보호)
- /auth/kakao/callback: 30/minute    (정상 흐름 여유)
- /auth/refresh       : 30/minute
- /auth/logout        : 60/minute
- /users/me           : 100/minute   (인증된 사용자)
- /users/{user_id}    : 60/minute    (조회)
- 기본                : 100/minute   (catch-all)

[키 함수]
- 인증 안된 요청: IP 기반
- 인증된 요청: user_id 기반 (IP 우회 방지)
"""

from collections.abc import Callable
from typing import Any, cast

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


def _key_func(request: Request) -> str:
    """Rate limit 키 결정.

    인증된 사용자: user_id 기반 (request.state.user_id 가 있으면)
    그 외: IP 기반

    IP 기반의 경우 X-Forwarded-For 헤더 신뢰 X (스푸핑 가능).
    Tailscale Funnel 환경에선 실제 IP 가 라즈베리파이의 tailscaled.
    """
    # 인증된 사용자면 user_id 사용
    user_id = getattr(request.state, "user_id", None)
    if user_id:
        return f"user:{user_id}"

    # 그 외 IP
    return f"ip:{get_remote_address(request)}"


def _get_storage_uri() -> str:
    """Redis URI (slowapi 가 쓸 백엔드).

    slowapi 의 형식: redis://[:password]@host:port/db
    """
    settings = get_settings()
    return settings.redis_url


# Limiter 인스턴스
# slowapi 가 자동으로 RateLimitExceeded 예외 발생
# 우리는 main.py 에서 예외 핸들러 등록
limiter = Limiter(
    key_func=_key_func,
    storage_uri=_get_storage_uri(),
    # 2026-11-30 (카오스 실험1): Redis 장애 시 모든 요청이 500 이 되던 문제 →
    # Pod 메모리 저장소로 같은 한도를 계속 적용하고, Redis 가 돌아오면 slowapi 가
    # 지수 백오프로 재확인해 자동 복귀한다. 미들웨어가 동기 호출이라 장애 시
    # 이벤트 루프가 오래 막히지 않도록 소켓 타임아웃을 1초로 짧게 둔다.
    in_memory_fallback_enabled=True,
    # slowapi 힌트는 Dict[str, str] 이지만 값은 redis 클라이언트 숫자 인자로 그대로 전달된다
    storage_options={"socket_connect_timeout": 1, "socket_timeout": 1},  # type: ignore[dict-item]
    # 기본 정책 (각 엔드포인트 데코레이터 없을 때)
    default_limits=["100/minute"],
    # X-RateLimit-* 헤더는 보내지 않음(False). 켜려면 엔드포인트가 Response 인자를 받아야 함
    headers_enabled=False,
)


def exempt[F: Callable[..., Any]](func: F) -> F:
    """limiter.exempt 의 타입 보존 래퍼 (slowapi 의 exempt 는 타입 힌트가 없다)."""
    return cast(F, limiter.exempt(func))  # type: ignore[no-untyped-call]


# 정책 상수 (가독성)
class RateLimits:
    """엔드포인트별 rate limit 정책."""

    # OAuth (CSRF + 부하 보호)
    KAKAO_LOGIN = "10/minute"
    KAKAO_CALLBACK = "30/minute"
    KAKAO_APP_EXCHANGE = "10/minute"  # 앱 일회용 코드 교환 (M14)

    # 비밀번호 찾기 (메일 스팸/코드 무차별 대입 방지)
    PASSWORD_RESET_REQUEST = "5/minute"
    PASSWORD_RESET_VERIFY = "10/minute"

    # JWT 관련
    REFRESH = "30/minute"
    LOGOUT = "60/minute"
    LOGOUT_ALL = "10/minute"  # 전체 디바이스 로그아웃은 드물어야

    # User
    USERS_ME = "100/minute"
    USERS_DETAIL = "60/minute"
    USERS_SEARCH = "60/minute"
    USERS_UPDATE = "30/minute"

    # CSP 위반 보고 (인증 없음 — 브라우저 자동 전송, 로그 폭주 방지, 감사 M3)
    CSP_REPORT = "30/minute"

    # 기본 (catch-all)
    DEFAULT = "100/minute"
