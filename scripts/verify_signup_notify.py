"""가입 Discord 알림 E2E 검증 (rollback — 실제 변경 없음, 2026-11-29).

이메일 가입(메일 인증 완료)·카카오 첫 로그인(자동 가입)에서만 한 번씩 알리고,
재인증·기존 카카오 사용자 로그인·무효 토큰·웹훅 미설정에선 알리지 않는지 확인한다.
총 사용자 수는 삭제 안 됐고 인증 마친 사용자만 센다.

실행:
    uv run python -m scripts.verify_signup_notify

실제 웹훅은 호출하지 않는다 — signup_notify 모듈의 설정·전송 함수를 바꿔 끼워 호출만 기록한다.
메일 인증 토큰 저장소도 가짜(메모리)라 Redis 를 건드리지 않는다.
"""

import asyncio
import sys
import uuid
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

import app.domain.users.signup_notify as signup_notify
import app.infra.db.models  # noqa: F401 — 전체 모델 로드(FK 참조 등록)
from app.domain.auth.kakao_schemas import KakaoUserInfo
from app.domain.auth.kakao_service import KakaoOAuthService
from app.domain.auth.service import AuthService
from app.domain.users.models import User
from app.domain.users.repository import UserRepository
from app.infra.db.engine import close_engine, init_engine

GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"

_results: list[bool] = []
calls: list[dict[str, Any]] = []
webhook_url = {"value": "https://discord.invalid/api/webhooks/test"}


def check(name: str, ok: bool) -> None:
    _results.append(ok)
    tag = f"{GREEN}PASS{RESET}" if ok else f"{RED}FAIL{RESET}"
    print(f"  [{tag}] {name}")


class FakeEmailVerifyRepo:
    """consume(token) → user_id (한 번만). Redis 대신 메모리."""

    def __init__(self) -> None:
        self.tokens: dict[str, UUID] = {}

    async def consume(self, token: str) -> UUID | None:
        return self.tokens.pop(token, None)


def install_fakes() -> None:
    signup_notify.get_settings = lambda: SimpleNamespace(  # type: ignore[assignment]
        discord_signup_webhook_url=webhook_url["value"]
    )

    def fake_notify(**kwargs: Any) -> None:
        calls.append(kwargs)

    signup_notify.notify_new_user = fake_notify  # type: ignore[assignment]


def kakao_info(kakao_id: int, nickname: str) -> KakaoUserInfo:
    return KakaoUserInfo.model_validate(
        {
            "id": kakao_id,
            "kakao_account": {
                "profile": {"nickname": nickname},
                "email": f"k{kakao_id}@clog.test",
                "is_email_valid": True,
                "is_email_verified": True,
            },
        }
    )


async def run(session: AsyncSession) -> None:
    repo = UserRepository(session)
    verify_repo = FakeEmailVerifyRepo()
    auth = AuthService(
        session=session,
        refresh_repo=None,  # type: ignore[arg-type] — 이 검증에선 안 씀
        user_repo=repo,
        email_verify_repo=verify_repo,  # type: ignore[arg-type]
        password_reset_repo=None,  # type: ignore[arg-type]
    )
    kakao = KakaoOAuthService(
        session=session,
        kakao_client=None,  # type: ignore[arg-type]
        state_repo=None,  # type: ignore[arg-type]
        refresh_repo=None,  # type: ignore[arg-type]
        user_repo=repo,
        app_code_repo=None,  # type: ignore[arg-type]
    )
    uid = uuid.uuid4().hex[:8]

    print("\n[1] 총 사용자 수 집계")
    base = await repo.count_verified_active()
    unverified = User(email=f"sn_u_{uid}@clog.test", nickname=f"sn_u_{uid}", auth_provider="local")
    session.add(unverified)
    await session.flush()
    check("인증 전 이메일 가입자는 세지 않음", await repo.count_verified_active() == base)

    print("\n[2] 이메일 가입 — 인증 완료 시 1회")
    verify_repo.tokens["t1"] = unverified.id
    ok = await auth.verify_email("t1")
    check("인증 성공", ok is True)
    check("알림 1회", len(calls) == 1)
    if calls:
        c = calls[-1]
        check("가입 경로 local", c["provider"] == "local")
        check("닉네임 전달", c["nickname"] == unverified.nickname)
        check("총 사용자 수 = 기존 + 1", c["total_users"] == base + 1)

    print("\n[3] 이미 인증된 사용자 재인증·무효 토큰 → 알림 없음")
    verify_repo.tokens["t2"] = unverified.id
    await auth.verify_email("t2")
    await auth.verify_email("no-such-token")
    check("추가 알림 없음", len(calls) == 1)

    print("\n[4] 카카오 — 첫 로그인(자동 가입) 1회, 재로그인 0회")
    kid = int(uuid.uuid4().int % 10**12)
    user, is_new = await kakao._get_or_create_user(kakao_info(kid, f"sn_k_{uid}"))
    check("새 사용자로 생성", is_new is True)
    check("알림 1회 추가", len(calls) == 2)
    if len(calls) == 2:
        check("가입 경로 kakao", calls[-1]["provider"] == "kakao")
        check("총 사용자 수 = 기존 + 2", calls[-1]["total_users"] == base + 2)
    _, is_new2 = await kakao._get_or_create_user(kakao_info(kid, f"sn_k_{uid}"))
    check("재로그인은 기존 사용자", is_new2 is False)
    check("재로그인 알림 없음", len(calls) == 2)

    print("\n[5] 웹훅 미설정(dev) → 알림 없음")
    webhook_url["value"] = ""
    other = User(email=f"sn_o_{uid}@clog.test", nickname=f"sn_o_{uid}", auth_provider="local")
    session.add(other)
    await session.flush()
    verify_repo.tokens["t3"] = other.id
    check("인증은 정상", await auth.verify_email("t3") is True)
    check("알림 없음", len(calls) == 2)

    print("\n[6] 알림 쪽 오류가 가입을 깨지 않음")
    webhook_url["value"] = "https://discord.invalid/api/webhooks/test"

    def broken(**_: Any) -> None:
        raise RuntimeError("boom")

    signup_notify.notify_new_user = broken  # type: ignore[assignment]
    third = User(email=f"sn_b_{uid}@clog.test", nickname=f"sn_b_{uid}", auth_provider="local")
    session.add(third)
    await session.flush()
    verify_repo.tokens["t4"] = third.id
    check("알림 함수가 예외여도 인증 성공", await auth.verify_email("t4") is True)


async def main() -> int:
    install_fakes()
    engine = init_engine()
    async with engine.connect() as conn:
        outer = await conn.begin()
        session = AsyncSession(
            bind=conn,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
            autoflush=False,
        )
        try:
            await run(session)
        finally:
            await session.close()
            await outer.rollback()  # 전부 되돌림 (DB 무변경)
    await close_engine()

    total = len(_results)
    passed = sum(_results)
    print(f"\n{'─' * 40}")
    if passed == total:
        print(f"{GREEN}ALL PASS{RESET}  ({passed}/{total})  — DB 변경 없음(rollback)")
        return 0
    print(f"{RED}FAILED{RESET}  ({passed}/{total})")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
