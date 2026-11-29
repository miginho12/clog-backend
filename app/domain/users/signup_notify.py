"""새 사용자 가입 알림 (2026-11-29).

가입이 "완료"되는 두 지점에서 부른다 — 이메일 가입은 메일 인증 완료, 카카오는 첫 로그인(자동 가입).
총 사용자 수 = 삭제되지 않았고 인증을 마친 사용자(인증 전 이메일 가입자는 로그인 불가라 제외).
알림은 부가 기능이라 여기서 나는 어떤 오류도 가입 응답을 깨지 않게 삼킨다.
"""

from app.core.config import get_settings
from app.core.logging import get_logger
from app.domain.users.models import User
from app.domain.users.repository import UserRepository
from app.infra.discord import notify_new_user

logger = get_logger(__name__)


async def announce_new_user(user_repo: UserRepository, user: User) -> None:
    if not get_settings().discord_signup_webhook_url:
        return  # 미설정(dev 등)이면 집계 쿼리도 하지 않는다
    try:
        total = await user_repo.count_verified_active()
        notify_new_user(nickname=user.nickname, provider=user.auth_provider, total_users=total)
    except Exception as e:  # noqa: BLE001
        logger.warning("signup_notify_failed", user_id=str(user.id), error_type=type(e).__name__)
