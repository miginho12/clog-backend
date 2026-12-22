# Changelog

## [1.3.0](https://github.com/miginho12/clog-backend/compare/v1.2.1...v1.3.0) (2026-12-22)


### 기능

* **worker:** Redis 재시도 경과를 로그로 남김 (retrying·recovered·retry_exhausted) ([#30](https://github.com/miginho12/clog-backend/issues/30)) ([8762f17](https://github.com/miginho12/clog-backend/commit/8762f17c02d51613c163f6c69c76e1ceaa14684f))

## [1.2.1](https://github.com/miginho12/clog-backend/compare/v1.2.0...v1.2.1) (2026-12-08)


### 버그 수정

* **health:** 응답 없는 DB 에서도 readiness DB 확인을 2초에 끊어 게이지·알림이 동작하게 ([#28](https://github.com/miginho12/clog-backend/issues/28)) ([65d823c](https://github.com/miginho12/clog-backend/commit/65d823c691d13c0329e281252e59b8d13588abda))

## [1.2.0](https://github.com/miginho12/clog-backend/compare/v1.1.1...v1.2.0) (2026-12-07)


### 기능

* **metrics:** readiness 의존성 확인 결과를 clog_dependency_up 게이지로 노출 ([#27](https://github.com/miginho12/clog-backend/issues/27)) ([68bea01](https://github.com/miginho12/clog-backend/commit/68bea0153b0719c02f1583994a294334a26af6ae))


### 버그 수정

* **worker:** Redis 장애 동안 종료하지 않고 기다렸다가 회복 즉시 이어가기 (카오스 실험1 후속) ([#23](https://github.com/miginho12/clog-backend/issues/23)) ([17f308a](https://github.com/miginho12/clog-backend/commit/17f308a6a82c3a0d65583e1009a89425f1feacde))

## [1.1.1](https://github.com/miginho12/clog-backend/compare/v1.1.0...v1.1.1) (2026-11-30)


### 버그 수정

* Redis 장애 시 degraded 모드로 버티기 (카오스 실험1 후속) ([#21](https://github.com/miginho12/clog-backend/issues/21)) ([ba84422](https://github.com/miginho12/clog-backend/commit/ba844220a243a996fbb7473f65a1beecb8bd7a4b))

## [1.1.0](https://github.com/miginho12/clog-backend/compare/v1.0.2...v1.1.0) (2026-11-29)


### 기능

* **auth:** 가입 완료 시 Discord 웹훅으로 운영자 알림 ([#18](https://github.com/miginho12/clog-backend/issues/18)) ([23c50df](https://github.com/miginho12/clog-backend/commit/23c50df6427c7a1c0a05e96cf4ee7a9b035ddad1))

## [1.0.2](https://github.com/miginho12/clog-backend/compare/v1.0.1...v1.0.2) (2026-11-12)


### 버그 수정

* **auth:** 카카오 프로필 이미지를 https 로 — secure_resource=true + 기존 http 행 변환 ([f0481c2](https://github.com/miginho12/clog-backend/commit/f0481c288ab963459faf54fb89622881ccf58d92))

## [1.0.1](https://github.com/miginho12/clog-backend/compare/v1.0.0...v1.0.1) (2026-11-11)


### 버그 수정

* **media:** 작은 영상·썸네일이 상한 크기로 확대되던 문제 ([db55727](https://github.com/miginho12/clog-backend/commit/db5572773cce501f8a2095cca53d25362cc1888e))
