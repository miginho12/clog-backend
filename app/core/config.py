"""애플리케이션 설정."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── 기본 정보 ──
    app_name: str = "clog-backend"
    app_version: str = "1.1.1"  # x-release-please-version (release-please 가 릴리스마다 갱신)
    environment: Literal["dev", "prod", "local"] = Field(default="local")

    # ── 서버 ──
    host: str = "0.0.0.0"
    port: int = 8000

    # ── 로깅 ──
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # ── CORS (Day 14 ⭐ 강화) ──
    # 환경별 허용 origin
    # local:  로컬 프론트엔드 개발용
    # dev:    K8s + Tailscale Funnel 환경
    # prod:   운영 도메인(2026-07-30, Cloudflare Tunnel 경유)
    cors_origins: list[str] = Field(
        default=[
            "http://localhost:3000",         # Next.js 로컬 개발
            "https://clog.tail099985.ts.net",  # Tailscale Funnel
            "https://climb-log.com",           # 운영 도메인 (Cloudflare Tunnel)
            # Capacitor 모바일 앱(2026-07-30) — capacitor.config.ts 의 androidScheme
            # 설정과 맞춰야 함. iOS 는 capacitor:// 고정, Android 는 명시적으로
            # https 로 지정(기본 http 는 CORS 이슈가 알려져 있음).
            "capacitor://localhost",
            "https://localhost",
        ]
    )

    # ── 데이터베이스 ──
    db_host: str = Field(default="localhost")
    db_port: int = Field(default=5432)
    db_name: str = Field(default="clog_dev")
    db_user: str = Field(default="clog")
    db_password: str = Field(default="")

    db_pool_size: int = Field(default=5)
    db_pool_max_overflow: int = Field(default=5)
    db_pool_timeout: int = Field(default=30)
    db_echo: bool = Field(default=False)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://"
            f"{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}"
            f"/{self.db_name}"
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url_safe(self) -> str:
        masked = "***" if self.db_password else "(empty)"
        return (
            f"postgresql+asyncpg://"
            f"{self.db_user}:{masked}"
            f"@{self.db_host}:{self.db_port}"
            f"/{self.db_name}"
        )

    # ── JWT ──
    jwt_private_key: str = Field(default="")
    jwt_private_key_path: str = Field(default="")
    jwt_public_key: str = Field(default="")
    jwt_public_key_path: str = Field(default="")

    jwt_access_token_expire_minutes: int = Field(default=60)
    jwt_refresh_token_expire_days: int = Field(default=7)

    jwt_issuer: str = Field(default="clog-backend")
    jwt_algorithm: Literal["RS256", "HS256"] = Field(default="RS256")

    # ── Redis ──
    redis_host: str = Field(default="localhost")
    redis_port: int = Field(default=6379)
    redis_password: str = Field(default="")
    redis_db: int = Field(default=0)
    redis_max_connections: int = Field(default=20)
    redis_socket_timeout: int = Field(default=5)
    redis_connect_timeout: int = Field(default=5)

    # ── 트랜스코딩 워커 (ARQ) ──
    # 작업 큐 전용 Redis DB (기존 캐시/세션과 분리)
    arq_redis_db: int = Field(default=1)
    # ffmpeg 트랜스코딩 프리셋 (벤치마크 근거: 720p CRF23)
    # 긴 변을 이 값 이하로 (비율 유지). 세로 영상도 안 짤림
    transcode_max_dimension: int = Field(default=1280)
    transcode_crf: int = Field(default=23)
    transcode_preset: str = Field(default="veryfast")
    transcode_audio_bitrate: str = Field(default="128k")
    # 워커 동시 처리 수 (라파이 부담 제한)
    transcode_max_jobs: int = Field(default=1)
    # 트랜스코딩 타임아웃 (초) — 일반 ffmpeg / 들찍 하위 프로세스 전체에 적용.
    # 900: prod 실측 들찍 0.176s/프레임(4K HEVC 1308프레임 233s, 2026-10-13) 기준
    # 4K60 60s(3600프레임) ≈ 630s 로 600s 를 넘을 수 있어 상향. arq job_timeout 은 +120 자동.
    transcode_timeout: int = Field(default=900)
    # 영상 정지 썸네일 긴 변 최대 크기 — 그리드 3열 타일용이라 본편 영상보다
    # 훨씬 작게 (용량/대역폭 절감)
    thumbnail_max_dimension: int = Field(default=480)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def redis_url(self) -> str:
        if self.redis_password:
            return f"redis://:{self.redis_password}@{self.redis_host}:{self.redis_port}/{self.redis_db}"
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def arq_redis_url(self) -> str:
        """ARQ 작업 큐용 Redis URL (전용 DB)."""
        if self.redis_password:
            return f"redis://:{self.redis_password}@{self.redis_host}:{self.redis_port}/{self.arq_redis_db}"
        return f"redis://{self.redis_host}:{self.redis_port}/{self.arq_redis_db}"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def redis_url_safe(self) -> str:
        if self.redis_password:
            return f"redis://:***@{self.redis_host}:{self.redis_port}/{self.redis_db}"
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

    # ── Kakao OAuth ──
    kakao_client_id: str = Field(default="")
    kakao_client_secret: str = Field(default="")
    kakao_redirect_uri: str = Field(
        default="http://localhost:8000/auth/kakao/callback"
    )
    # 카카오 콜백 처리 후 사용자를 돌려보낼 프론트엔드 주소
    # 백엔드가 토큰을 fragment로 붙여 {frontend_url}/auth/callback 로 302
    frontend_url: str = Field(default="http://localhost:5173")
    # 앱(Capacitor) 로그인 복귀 주소 (감사 M14) — 시스템 브라우저에서 카카오 로그인 후
    # 이 커스텀 스킴으로 302 → OS 가 앱을 연다. 토큰 대신 일회용 코드만 싣는다.
    app_redirect_uri: str = Field(default="com.climblog.app://auth/callback")

    kakao_authorize_url: str = "https://kauth.kakao.com/oauth/authorize"
    kakao_token_url: str = "https://kauth.kakao.com/oauth/token"
    kakao_user_info_url: str = "https://kapi.kakao.com/v2/user/me"

    # ── SMTP (이메일 인증) ──
    smtp_host: str = Field(default="smtp.gmail.com")
    smtp_port: int = Field(default=587)
    smtp_user: str = Field(default="")  # Gmail 주소 (Secret 주입)
    smtp_password: str = Field(default="")  # Gmail 앱 비밀번호 (Secret 주입)
    smtp_from_name: str = Field(default="Clog")

    # ── Discord 가입 알림 (2026-11-29) ──
    # 웹훅 URL(비밀, prod 만 Secret 주입). 비어 있으면 알림 꺼짐(dev·로컬·CI 기본)
    discord_signup_webhook_url: str = Field(default="")
    # 이메일 인증 토큰 유효시간 (초). 기본 24시간
    email_verify_ttl_seconds: int = Field(default=86400)
    # 비밀번호 찾기: 6자리 코드 유효시간 (초). 기본 3분(시안 카운트다운과 동일)
    password_reset_code_ttl_seconds: int = Field(default=180)
    # 비밀번호 찾기: 코드 확인 후 발급하는 재설정 토큰 유효시간 (초). 기본 10분
    password_reset_token_ttl_seconds: int = Field(default=600)

    # ── MinIO (오브젝트 스토리지 / 미디어 업로드) ──
    # 내부: 백엔드가 presigned 발급/관리에 쓰는 클러스터 내부 엔드포인트
    minio_endpoint: str = Field(default="minio.storage.svc.cluster.local:9000")  # 감사 M4: storage 네임스페이스
    # 외부: presigned URL 호스트 (브라우저가 닿는 주소). 비면 endpoint 로 폴백
    minio_public_endpoint: str = Field(default="")
    minio_access_key: str = Field(default="")
    minio_secret_key: str = Field(default="")
    minio_bucket: str = Field(default="clog-media")
    # 내부 통신은 http (TLS 종단은 외부 노출 계층에서)
    minio_secure: bool = Field(default=False)
    # presigned 유효시간(초) + 업로드 제한
    minio_presign_expiry: int = Field(default=300)  # 5분
    media_max_image_bytes: int = Field(default=10 * 1024 * 1024)   # 10MB
    # 500MB: 분할 업로드로 Cloudflare 요청당 100MB 한도를 우회(2026-10-13). 길이 60s 상한은 유지.
    # 워커 실측(prod 사양 3코어/1Gi): 4K60 H.264 419MB 일반 143s/345MB·들찍 264s/552MB, HEVC 일반 324s/401MB.
    media_max_video_bytes: int = Field(default=500 * 1024 * 1024)  # 500MB
    # 영상 길이(초) 상한 — 클라이밍 시도는 아무리 길어도 2분 안팎이라 60초로 제한.
    # 용량만으론 비트레이트에 따라 저화질 장시간 영상이 상한 안에 들어올 수
    # 있어(2026-07-27), ffprobe 로 실제 길이를 별도 검증한다.
    media_max_video_duration_seconds: int = Field(default=60)
    # 분할(multipart) 업로드 — Cloudflare 가 요청 1건당 100MB 를 넘으면 413 으로 끊어
    # (2026-10-13 실측: 99MB 통과 / 101MB 413), 큰 영상은 조각으로 나눠 올린다.
    # 16MB: 100MB 한도 대비 충분히 작고, 느린 모바일(2Mbps)에서도 조각당 ~64s 라
    # Cloudflare 응답 대기(100s) 안에 들어온다. MinIO(S3) 최소 조각 크기는 5MB.
    media_multipart_part_size: int = Field(default=16 * 1024 * 1024)
    # 조각 URL 유효시간 — 500MB 를 느린 망으로 올리는 시간을 덮도록 1시간.
    # 만료돼도 status API 가 빠진 조각 URL 을 재발급하므로 이어 올리기 가능.
    media_multipart_presign_expiry: int = Field(default=3600)

    oauth_state_ttl_seconds: int = Field(default=300)
    # 앱 로그인 일회용 코드 수명 — 브라우저 → 앱 전환 + 교환 요청이면 충분 (M14)
    oauth_app_code_ttl_seconds: int = Field(default=60)

    # ── 메타 ──
    @property
    def is_production(self) -> bool:
        return self.environment == "prod"

    @property
    def is_local(self) -> bool:
        return self.environment == "local"

    @property
    def is_simulation_login_enabled(self) -> bool:
        """⭐ Day 14: /auth/login 시뮬레이션 엔드포인트 활성화 여부.

        local 환경에서만 활성화 (개발 편의).
        dev/prod 에선 비활성 (보안).
        """
        return self.environment == "local"

    def get_jwt_private_key(self) -> str:
        if self.jwt_private_key:
            return self.jwt_private_key.replace("\\n", "\n")
        if self.jwt_private_key_path:
            return Path(self.jwt_private_key_path).read_text()
        raise ValueError(
            "JWT private key not configured. "
            "Set JWT_PRIVATE_KEY (content) or JWT_PRIVATE_KEY_PATH (file)."
        )

    def get_jwt_public_key(self) -> str:
        if self.jwt_public_key:
            return self.jwt_public_key.replace("\\n", "\n")
        if self.jwt_public_key_path:
            return Path(self.jwt_public_key_path).read_text()
        raise ValueError(
            "JWT public key not configured. "
            "Set JWT_PUBLIC_KEY (content) or JWT_PUBLIC_KEY_PATH (file)."
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
