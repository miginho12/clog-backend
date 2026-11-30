# Changelog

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
