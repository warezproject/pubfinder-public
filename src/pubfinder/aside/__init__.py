"""Aside CLI 어댑터. 사용자가 설치하고 로그인한 Aside CLI(`aside`)를 하위 프로세스로 부른다.

쓰는 접점: `--version`, `account status`, `host profiles`, `exec`, `repl`, `session stop`, `session list`,
`session inspect --json`(2.x), 세션 폴더(`<home>/u/<n>/sessions/<날짜>_<세션ID>/artifacts/`, 1.x는 `messages.jsonl`도),
계정 폴더의 `state.db`(2.x 턴 기록, 읽기 전용)와 `artifacts/cpf/<run_id>/`(지시 파일), `aside-daemon` 프로세스 판.
"""
