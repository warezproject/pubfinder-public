# Aside 접점

이 프로그램이 기대는 Aside의 명령·파일·도구 이름이다. Aside가 갱신되면 이 가운데 하나가 바뀌어 깨질 수 있다.
갱신 뒤에는 `check-aside`로 점검한다.

2026-11-15에 Aside CLI 1.26.1113.1717의 `--help`(`aside`, `exec`, `repl`, `session`)와 `guide` 첫 부분을 읽었다.
2026-12-21에 Aside 2.x(CLI 2.26.1220.1820, 데몬 2.26.1220.2046)의 같은 도움말을 다시 읽고 실제 세션으로 아래 바뀐 점을 확인했다.

## Aside 2.x에서 바뀐 점(2026-12-21 확인, pubfinder 0.3.0에서 반영)

| 바뀐 점 | 확인한 모양 | pubfinder가 하는 일 |
| --- | --- | --- |
| `aside exec` 세션은 저장하지 않는 세션(`ephemeral: true`)이다 | 세션 폴더에 `artifacts/`·`tmp/`만 생기고 `messages.jsonl`이 없다(12월 초부터 새 세션 모두) | 세션 기록을 `aside session inspect <ID> --json`과 계정 DB의 턴 기록으로 읽는다(아래) |
| `aside session inspect <ID> --json` | `{"session": {"id", "status", "model": {"provider", "modelId", …}, "ephemeral", "permissionMode", …}, "answer", "error"}` | 상태·마지막 답·오류·모델(턴 기록이 없을 때)을 읽는다. 실행 기록 `exec-<역할>/session/session.json`에 줄여 남긴다 |
| 계정 DB `<계정 폴더>/state.db`의 `session_turns` 표 | 세션마다 `final_assistant_message`(실제 응답한 `provider`·`model`이 붙은 메시지 목록), `token_usage`(`input`·`output`·`cacheRead`·`totalTokens`·`cost.total`), `aborted_at`·`abort_reason` | 읽기 전용(`mode=ro`)으로 열어 사용량·비용과 실제 응답 모델을 읽는다. 못 읽으면 사용량은 모름(null)으로 두고 조사는 그대로 돈다. 공개 문서에 없는 접점이다 |
| 세션 파일 권한 `guard`(기본) | 세션이 읽을 수 있는 곳은 계정 폴더(`~/.aside/u/0`), 문서, 다운로드, 그 세션 폴더뿐이다. 그 밖(예: `%LOCALAPPDATA%`, 바탕 화면, 다른 드라이브)은 `Path escapes Project and session roots`로 막힌다 | 조사 지시 파일을 실행 기록 폴더가 아니라 계정 폴더 `artifacts/cpf/<run_id>/<역할>/instructions.txt`에 쓰고 세션이 끝나면 지운다(실행 기록에는 사본). 실행이 끝나면 계정 폴더의 `artifacts/cpf/<run_id>` 폴더를 통째로 지운다(2.x 세션이 `./artifacts/…`를 계정 폴더 기준으로 풀어 결과·PDF를 남기기도 한다. 결과 파일은 먼저 실행 기록에 복사한다). 그전에는 exe를 바탕 화면·다른 드라이브에 두면 지시 파일을 못 읽었다 |
| `--json` 옵션(`exec`·`session list`·`session inspect`) | `exec --json`은 표준출력에 `{"session":{"id"},"outcome","answer","error"}`만 쓰고 표준오류의 `created new session` 줄을 쓰지 않는다 | `exec`에는 쓰지 않는다. 시간 초과·취소 때 세션을 멈추려면 세션 ID를 실행 중에 알아야 한다 |
| 쓸 수 없는 모델 문구 | 연결하지 않은 공급자와 없는 모델 이름이 모두 ` • Error Model <provider/model> is not available for this account.`(종료 코드 1, 세션은 `errored`) | 예전처럼 연결·인증 문제로 보고 대체 모델이 있으면 바꾼다. 2.x 문구로는 모델 이름 오타와 미연결 공급자를 가를 수 없다 |
| `session list` 출력 | 머리줄 `ID STATUS TYPE TITLE UPDATED` 뒤 탭으로 나눈 줄 | 첫 두 칸(ID, 상태)만 읽어 그대로 맞는다 |
| REPL 꼬리표 | 데몬이 스크립트를 돌리면 표준오류에 `[ok \| 5ms]`·`[error \| 5ms]` | 실패했는데 꼬리표가 없으면 데몬에 닿지 못한 일시 실패로 보고 15초 뒤 한 번 더 한다 |
| CLI 2.x와 1.x 데몬이 함께 도는 경우 | 탭 연결은 되는데 조사 세션이 `Failed to connect chat websocket`으로 끝난다(2026-12-07 관측) | 사전 확인에서 데몬 판(`aside-daemon` 프로세스 파일 판)의 앞자리가 CLI와 다르면 멈추고 Aside 앱을 다시 켜라고 한다. 세션이 이 오류로 끝나면 `research_unavailable:session_connection`이고 대체 모델로 바꾸지 않는다 |

1.x 세션 폴더에 `messages.jsonl`이 있으면 예전처럼 그것을 읽는다.

## CLI 명령

| 접점 | 쓰는 곳 | CLI 도움말에 있음 |
| --- | --- | --- |
| `aside --version` | 사전 확인, 실행 기록 | 예 |
| `aside account status --account <계정>` 출력의 `<계정> … signed in` 줄 | 로그인 확인 | 명령은 예, 출력 모양은 아니오 |
| 앱이 꺼졌을 때 문구(`isn't running`, `Start Aside Browser`, `is not connected to the daemon`) | 앱 꺼짐 판정 | 아니오 |
| `aside host profiles --host <호스트>` 출력의 `<UUID> <이름> connected` 줄 | 프로필 하나로 정하기 | 명령은 예, 출력 모양은 아니오 |
| `aside exec --account --host [--profile] --model --effort --speed <지시>` | 조사·확인·대조 세션 | 예 |
| 표준오류의 `created new session: <ID>` 줄 | 세션 ID 읽기 | 아니오(도움말은 세션 ID가 표준오류로 간다고만 적음) |
| 세션을 띄우지 못한 `exec`의 표준출력 또는 표준오류 ` • Error <문구>` 줄 | 기동 실패·쓸 수 없는 모델 판정 | 아니오 |
| `aside session stop --account <계정> <ID>` | 시간 초과·중단 때 이 프로그램의 세션만 멈춤 | 예 |
| `aside session list --account <계정>` 출력의 `<ID> <상태>` 줄 | 중단 때 실행 중인지 보기 | 명령은 예, 출력 모양은 아니오 |
| `aside session inspect --account <계정> --host <호스트> <ID> --json` | 2.x 세션 기록(상태·모델·마지막 답·오류) | 예(2.x) |
| `aside-daemon` 프로세스 파일의 판(PowerShell `Get-Process`) | CLI와 데몬의 판 앞자리 비교 | 아니오 |
| 데몬 `http://127.0.0.1:21420/health`의 `{"ready": true}` | 데몬이 준비됐는지 보기(CLI를 부르기 전, 0.3.2부터) | 아니오 |
| `aside repl --account --host [--profile] <스크립트>` | 근거 다시 열기, 브라우저 연결 확인 | 예(제한 120초) |

## 파일

| 접점 | 쓰는 곳 | 공개 문서 |
| --- | --- | --- |
| `%LOCALAPPDATA%\Aside\User Data\lockfile`(앱이 켜져 있는 동안 다른 프로그램이 열지 못한다) | 앱이 켜져 있는지 보기(0.3.2부터) | 아니오 |
| 세션 폴더 `<홈>/u/<번호>/sessions/<날짜>_<세션ID>/` | 결과 파일·세션 기록 찾기 | 아니오 |
| 세션 폴더의 `messages.jsonl`(role, model, provider, usage, stopReason, errorMessage, content) | 1.x: 모델 확인, 사용량, 오류 분류, 대조 답, 잔액 부족 판정 | 아니오 |
| 계정 폴더 `state.db`의 `session_turns`(final_assistant_message, token_usage, aborted_at, abort_reason) | 2.x: 사용량·비용, 실제 응답 모델 | 아니오 |
| 계정 폴더 아래 `artifacts/cpf/<run_id>/<역할>/instructions.txt` | 조사 지시 본문(세션이 읽는다, 끝나면 지운다) | 아니오 |
| 세션 폴더 아래 `./artifacts/…`에 조사 세션이 저장한 결과 JSON | 조사 결과 받기 | 아니오 |
| 계정 폴더 아래 같은 경로(세션 폴더에 없을 때) | 조사 결과 받기 | 아니오 |

## REPL 전역 이름

`openTab`, `closeTab`, `listBrowserTabs`, `sleep`, `fetch`, `Buffer`, 탭의 `evaluate`·`content`·`url`·`title`·`frames`·`mouse.click`,
프레임의 `url`·`locator`. 도움말은 Playwright 꼴 JavaScript라고만 적는다.

## 조사 세션 도구 이름(지시문에 적는 것)

`fs.mkdir`, `fs.writeFile`, `aside.pdf.extractText`, `aside.pdf.renderPages`. 근거 도구 값 `aside_native_browser`.

`fs.readFile(<절대 경로>, "utf8")`: 조사 세션이 지시 파일을 읽는 데 쓴다(2026-11-25 더함). 0.3.0부터 지시 파일은
계정 폴더 `artifacts/cpf/<run_id>/<역할>/instructions.txt`에 있다(Aside 2.x 세션이 읽을 수 있는 곳). 그전에는 실행 기록 폴더의
`exec-<역할>/instructions.txt`였고 지금도 사본을 남긴다. 지시 파일은 절대 경로(슬래시 표기)로 알려 준다.
2026-11-25에 실제 Aside로 한 건을 두 번 돌렸다(`claude-code/claude-sonnet-5-5`, medium). 1차·2차 세션 모두 첫 도구 호출로 지시 파일(약 5,500~5,900자)을
잘림 없이 읽고 결과 파일을 남겼다. 세션에 보낸 지시는 약 890자였다(이전에는 약 6천 자). 끝까지 돈 실행은 verified, 13항목 중 10항목 채택으로
11-15 측정의 같은 입력과 같았다. 못 읽으면 세션이 `INSTRUCTIONS_UNREADABLE <run_id>`로 끝나고 실패 사유가 `instructions_unreadable`로 남는다.
그때는 `[aside] instructions_file = false`로 끈다.

## 점검

```
python -m pubfinder check-aside --model provider/model-name --effort low
python -m pubfinder check-aside --with-exec --model provider/model-name --effort low
```

기본 점검은 모델을 부르지 않는다(판, 로그인, 프로필, REPL, `https://example.com/` 화면, 공개 PDF 하나).
`--with-exec`는 웹을 쓰지 않는 짧은 세션 하나를 띄워 세션 ID 읽기, 결과 파일, 세션 기록, 세션 목록까지 본다. 모델 사용량을 쓴다.
Aside 앱(데몬) 판을 읽을 수 있으면 `daemon_version` 줄이 더 나온다.

2026-12-21 Aside 2.x에서 0.3.0의 `check-aside --with-exec`는 모든 줄이 통과했다(세션 기록 출처 `session_inspect`, 모델 확인 matched,
사용량 약 5만 토큰·0.07달러). 0.2.0은 같은 Aside에서 `transcript` 줄이 `session_record_missing`으로 실패했다.

2026-11-25 사용자 PC의 화면 점검(모델까지 점검)에서 세션 ID 읽기와 세션 폴더 찾기가 맞았다.
공급자가 잔액 부족으로 거절한 세션의 `messages.jsonl`은 `model`·`provider`가 붙은 assistant 줄 하나에
`errorMessage`가 `400 {"type":"error","error":{"type":"invalid_request_error","message":"Your credit balance is too low ..."}}` 꼴이었다
(토큰 0, 최종 답 없음). 이 모양으로 잔액 부족을 가르고 대체 모델로 바꾼다. 결과 파일 접점은 이 점검에서 보지 못했다.

같은 날 사용자 승인을 받고 이 저장소에서 `claude/claude-sonnet-5-5`로 모델 세션 하나를 띄웠다. Aside는 세션을 만든 뒤(`created new session` 줄)
표준오류에 ` • Error Requested model claude/claude-sonnet-5-5 is not available for this account. Connect the provider or choose an available model.`을
쓰고 종료 코드 1로 끝났다. 세션 폴더는 생겼지만 `messages.jsonl`은 없었다. 그전까지는 표준출력만 읽어 이 문구를 놓쳤다.
Claude 구독으로 연결한 모델의 Aside 이름은 `claude-code/claude-sonnet-5-5`다(같은 PC에서 Aside를 쓰는 다른 프로젝트 설정을 사용자가 확인해 알려 줌).
이 이름으로 같은 점검 세션을 다시 띄우니 종료 코드 0, 세션 폴더의 결과 파일 읽기, 세션 기록 모델 `claude-sonnet-5-5`(모델 확인 matched), 세션 목록 `idle`까지 모두 맞았다.
