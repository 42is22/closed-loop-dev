# -*- coding: utf-8 -*-
"""closed-loop-dev 하네스 라이브러리.

모듈 경계:
    config   — ``.cld/config.toml`` 찾기 · 읽기 · 기본값
    mdtext   — 마크다운 절 · 울타리 블록 추출(문서 형식의 SSOT 는 templates/)
    patch    — 정확한 자리 치환(줄 끝 보존 · 한 번만)
    prompt   — Phase 세션 프롬프트 조립 · 검사
    handover — 인수인계 항목 신설 · 네 칸 검사
    status   — 마스터 플랜 표 · 인수인계 최신 항목 요약
    gates    — 설정의 게이트 고르기(plan) · 실행 · 요약
    tree     — 커밋을 깨끗한 트리로 풀기
    verify   — 검증 범위(커밋 · 바뀐 파일 · 관점 제안)
    hooks    — Claude Code 훅 진입점(세션 시작 · git 가드 · 멈출 때 알림 · 압축 지시)
    gitallow — 가드가 막은 명령에서 설정이 연 커밋 · 푸시를 가려내기
    githook  — 로컬 pre-push 훅 깔기 · 지우기 · 상태
    worktree — 딸린 워크트리에 주 작업 폴더의 cld 설정 깔기
    initcmd  — 대상 저장소에 틀 깔기
    copies   — 복사본(스킬 · 에이전트 · 규칙 · 훅 설정 · 하네스 사본) 대조 · 갱신
    doctor   — 설치 진단(읽기만)
    evidence — 게이트 증거(summary.json) 읽기 · 판정
    ledger   — 검증 장부 읽기 · 줄 붙이기
    checks   — 끝내기 · 출하 점검(check · ship check · 읽기만)
    mergecheck — 머지 점검(merge check · 읽기만) — 두 쪽과 결과를 대 본다
"""

__version__ = "0.6.0"
