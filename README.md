# pubfinder

논문명, 학술대회명, 저자를 입력하면 학술대회 발표 정보를 찾아 주는 Windows 프로그램입니다.
발표일, 세션, 행사 기간, 장소, 개최국 등 13개 항목을 근거 주소, 원문 인용과 함께 보여 줍니다. 학술지 논문은 지원하지 않습니다.

조사는 [Aside](https://aside.com) 브라우저 에이전트가 합니다. 같은 논문을 두 번 따로 조사해 값이 일치하는 항목만 채택하고, 한쪽만 찾은 항목은 한 번 더 확인합니다.

한 건에 보통 1~4분, 모델 사용료는 평균 0.35달러 정도입니다. 추가 확인을 하면 0.1달러쯤 더 듭니다.

**English:** pubfinder finds conference presentation details (date, session, venue, host country, etc.) from a paper's title, conference and authors.
It runs two independent [Aside](https://aside.com) research sessions, checks the quoted sources, and adopts only the values that agree.
The app and documentation are in Korean. An Aside account with a connected model provider is required; a lookup costs about USD 0.35 on average.

## 준비

Windows 10(22H2 이상)이나 Windows 11, 64비트가 필요합니다.

1. [Aside](https://aside.com)를 설치하고 로그인합니다.
2. Aside 설정에서 모델 공급자를 연결합니다. 창의 기본 모델은 Claude Sonnet 5.6이라, Claude 계정(구독)이나 Anthropic API를 연결하면 바로 쓸 수 있습니다.
3. Aside 앱의 Settings > Developers에서 Aside CLI를 설치합니다([Aside 문서](https://docs.aside.com/help/developers)).
4. PowerShell에서 CLI의 버전을 확인하고 로그인합니다. 버전은 2.x여야 합니다. 1.x라면 `aside update`로 올립니다.

   ```powershell
   & "$env:LOCALAPPDATA\Aside\CLI\current\aside.exe" --version
   & "$env:LOCALAPPDATA\Aside\CLI\current\aside.exe" login
   ```

   로그인 코드는 Aside 앱 설정(Settings)의 Devices 화면에서 승인합니다.

## 창으로 쓰기

1. [Releases](https://github.com/warezproject/pubfinder-public/releases/latest)에서 `pubfinder-windows.zip`을 받아 압축을 풉니다.
2. 풀린 `pubfinder` 폴더를 통째로 원하는 곳에 둡니다. `pubfinder.exe`만 따로 옮기면 켜지지 않습니다. 바탕 화면에서 켜려면 `pubfinder.exe`의 바로 가기를 만듭니다.
3. `pubfinder.exe`를 실행합니다. 서명이 없어 Windows 경고가 뜰 수 있습니다. **추가 정보 → 실행**을 누르세요. 기관 PC에서는 보안 정책으로 막힐 수 있습니다.
4. 얼마나 꼼꼼히 찾을지 고르고 **시작하기**를 누릅니다. 나중에 **설정**에서 바꿀 수 있습니다. 다른 공급자의 모델을 쓰려면 먼저 이 화면에서 **바꾸기**를 누르고, **직접 적기**를 골라 Aside에 나온 모델 이름을 적습니다.
5. 논문 제목, 학술대회, 저자를 적고 **조사 시작**을 누릅니다. 결과에서 항목을 누르면 근거 문장과 주소가 나오고, 두 조사의 답이 다르면 조사마다 낸 답도 나옵니다.

![조사 결과 화면. 왼쪽에는 항목, 오른쪽에는 고른 항목의 근거 문장과 주소가 있다](docs/window.png)

지어낸 논문으로 만든 화면입니다.

여러 편은 **여러 편 조사**에서 CSV 파일로 한꺼번에 조사합니다. 양식은 **예시 파일 받기**로 받습니다. 결과는 엑셀 파일(.xlsx)이나 CSV로 저장할 수 있습니다.
한 편에서 오류가 나도 나머지는 계속 조사합니다. Aside가 꺼지는 것처럼 계속할 수 없는 문제가 생기면 멈추고, 남은 논문은 같은 화면에서 이어서 조사할 수 있습니다. 창을 닫거나 PC가 꺼져도 남은 논문은 다음에 **여러 편 조사**에서 이어서 할 수 있습니다.

설정(`pubfinder.local.toml`)과 결과(`pubfinder-runs`)는 `%LOCALAPPDATA%\pubfinder`에 저장됩니다. 0.4.0부터는 새 버전을 폴더째 바꿔도 그대로 이어집니다.
프로그램을 지우려면 `pubfinder` 폴더를 지웁니다. 설정과 지난 결과까지 지우려면 `%LOCALAPPDATA%\pubfinder` 폴더도 지웁니다.

**0.3 버전을 쓰던 경우 예전 폴더를 먼저 지우지 마세요.** 0.3의 설정과 결과는 예전 `pubfinder.exe`와 같은 폴더에 있습니다. 새 폴더는 예전 폴더에 덮어쓰거나 그 안에 넣지 말고 다른 곳에 두세요.
예전 pubfinder를 닫고 새 `pubfinder.exe`를 켠 뒤, 처음 화면에서 **전에 쓰던 기록 가져오기**를 눌러 예전 폴더를 고릅니다. 설정과 지난 결과가 복사되면 예전 폴더를 지워도 됩니다. 이미 **시작하기**를 눌렀다면 **설정 → 전에 쓰던 기록 → 가져오기**에서 지난 결과만 가져올 수 있습니다.

## 명령줄로 쓰기

Python 3.11 이상이 필요합니다.

```powershell
git clone https://github.com/warezproject/pubfinder-public.git
cd pubfinder-public
python -m pip install -e .
```

`pubfinder.local.toml`을 만들고 모델과 추론 강도를 적습니다.

```toml
[aside]
model = "anthropic/claude-sonnet-5-6"
effort = "medium"
```

점검한 뒤 조사합니다.

```powershell
python -m pubfinder check-aside --config pubfinder.local.toml
python -m pubfinder search --config pubfinder.local.toml --title "논문명" --venue "학술대회명 2026" --author "저자1" --author "저자2" --year 2026
```

| 명령 | 설명 |
| --- | --- |
| `search` | 논문 한 편 조사 |
| `check-aside` | Aside 연결 점검. `--with-exec`를 붙이면 모델 응답까지 확인(약 0.07달러) |
| `verify <result.json>` | 저장된 결과의 판정을 다시 계산해 비교 |
| `app` | 창 열기. 설정과 결과는 현재 폴더에 저장하고, `--data-dir`로 바꿀 수 있음 |

`search`에서 자주 쓰는 옵션입니다. 전체 목록은 `search --help`로 볼 수 있습니다.

| 옵션 | 설명 |
| --- | --- |
| `--year` | 발표 연도. 연도를 알 수 없으면 개최국과 국내·국제 구분은 확인하지 않습니다 |
| `--no-confirmation` | 한 조사에서만 찾은 항목의 추가 확인 생략 |
| `--fallback-model` | 사용량 한도, 잔액 부족, 연결 문제로 모델을 쓸 수 없을 때 대신 쓸 모델 |
| `--research-timeout` | 조사 세션 하나의 제한 시간(초, 기본 1200) |
| `--json` | 결과를 JSON으로 출력 |

`--year`와 `--json`을 뺀 옵션은 설정 파일에도 적을 수 있습니다(`--no-confirmation`은 `[research]`의 `confirmation = false`). 쓸 수 있는 키는 [config.py](src/pubfinder/config.py)에 있습니다.
종료 코드는 0(조사 완료), 1(조사 실패), 2(입력·설정 오류)입니다.

exe로도 `search`, `check-aside`, `verify`를 쓸 수 있습니다. 설정 파일을 주지 않으면 창에서 정한 설정을 쓰고, 결과도 창의 **지난 결과**에 나옵니다. 빈칸이 든 값은 작은따옴표 안에 큰따옴표를 한 번 더 넣습니다.

```powershell
Start-Process -Wait -NoNewWindow .\pubfinder.exe -ArgumentList 'check-aside','--with-exec'
Start-Process -Wait -NoNewWindow .\pubfinder.exe -ArgumentList 'search','--title','"논문명"','--venue','"학술대회명 2026"','--author','"저자1"','--year','2026'
```

## 결과

지어낸 논문으로 만든 명령줄 예시이고, 일부 줄만 옮겼습니다.

```
상태: verified (확인됨. 발표일과 제목을 확인했습니다. 같은 논문인지는 근거를 한 번 열어 확인하세요.)
  ✓ 발표일: 2026-06-10 (원문 확인) https://imagconf.example.org/2026/program
  ✓ 장소: Busan, Republic of Korea (원문 확인) https://imagconf.example.org/2026/
  ✓ 세션: B2: Probing Methods (원문 확인, 한 번 더 확인해 일치) https://imagconf.example.org/2026/program
  · 발표 시각: 확인 못 함 - 두 조사 모두 찾지 못함
```

| 상태 | 창의 목록에 나오는 말 | 의미 |
| --- | --- | --- |
| `verified` | 확인됨, 제목 다름 | 발표일과 제목을 확인. 찾은 제목이 입력과 다르면 '제목 다름' |
| `partial` | 발표일 확인 안 됨, 제목 확인 안 됨, 행사 정보만 확인 | 일부 항목만 확인 |
| `not_verified` | 확인된 것 없음 | 확인한 항목 없음 |
| `not_found` | 찾지 못함 | 논문을 찾지 못함(발표하지 않았다는 뜻은 아님) |
| `blocked` | 접근 막힘 | 사이트 접근이 막힘 |
| `failed` | 시간이 넘음 같은 까닭, 멈춤 | 조사를 끝내지 못함 |

- **조사 항목:** 행사명, 시작일, 종료일, 주관, 장소, 개최국, 국내·국제 구분, 발표일, 한글 제목, 영문 제목, 저자, 세션, 발표 시각
- **확인**은 따로 한 두 조사의 값이 같다는 뜻이고, **원문 확인**은 근거 페이지를 다시 열었을 때 그 문장이 실제로 있었다는 뜻입니다. 창에는 '따로 두 번 찾은 답이 같아요', '근거 페이지에 이 문장이 있어요'로 나옵니다.
- 일본어·중국어 근거 문장은 숫자와 영문만 비교합니다. 낱말이 달라도 있다고 나오거나, 그대로 있어도 짧아서 비교하지 못했다고 나올 수 있으니 근거 페이지에서 직접 확인하세요.
- 확인된 값도 틀릴 수 있으니 중요한 정보는 근거 페이지에서 확인하세요.

각 조사가 낸 값, 확인하지 못한 까닭, 사용료는 `pubfinder-runs/<실행 ID>/result.json`에 저장됩니다. 판정 기준은 [채택 규칙](docs/adoption-rules.md)에 있습니다.

## 정확도

2026년 11월에 공개 일정표가 있는 논문 40편으로 측정했습니다. 모델은 Claude Sonnet 5.5(추론 강도 medium)였고, 추가 확인 기능이 들어가기 전의 결과입니다.

| | 2025년 행사 20편 | 2026년 행사 20편 |
| --- | --- | --- |
| 공식 페이지에서 논문을 찾음 | 19편 | 16편 |
| 평균 시간 | 124초 | 138초 |
| 평균 사용료 | 0.34달러 | 0.36달러 |

논문을 찾지 못한 5편에서 틀린 값을 채택한 경우는 없었습니다. 자세한 결과: [2025년](docs/measurement-2026-11-15.md), [2026년](docs/measurement-2026-events.md)

## 문제 해결

| 오류 코드 | 해결 방법 |
| --- | --- |
| `aside_not_running`, `aside_browser_unavailable`, `aside_preflight_timeout`, `aside_repl_`로 시작하는 코드 | Aside 앱을 켜거나 다시 시작 |
| `aside_daemon_unresponsive`, `aside_daemon_version_mismatch`, `session_connection` | Aside를 트레이까지 완전히 종료한 뒤 다시 실행 |
| `aside_account_not_signed_in` | `aside login` 실행 |
| `aside_executable_missing` | Aside CLI를 설치하거나 설정의 'Aside 위치'에서 선택 |
| `aside_version_failed`, `aside_launch_failed` | 설정의 'Aside 위치'를 비우고, PowerShell에서 `aside --version`이 되는지 확인 |
| `out_of_credit` | 모델 공급자 잔액을 충전하거나 설정의 '못 쓸 때 대신 쓸 모델' 지정 |
| `research_unavailable` | 모델 연결과 사용량 한도 확인 |
| `incomplete` | 제한 시간을 늘려 다시 실행 |
| `instructions_unreadable` | 설정 파일 `[aside]`에 `instructions_file = false` 추가 |
| `result_missing`, `invalid_result`, `research_not_started`, `unexpected_error` | 다시 실행 |
| `Failed to load Python DLL` | 압축을 모두 푼 뒤 `pubfinder` 폴더 안의 `pubfinder.exe`를 실행 |

## 주의할 점

- 조사 중에는 다른 Aside 작업을 함께 돌리지 마세요. 세션이 엉킬 수 있습니다.
- Aside가 업데이트되면 동작하지 않을 수 있습니다. 업데이트한 뒤에는 **설정 → 점검하기**(명령줄은 `check-aside`)를 먼저 하세요.
- 약칭이 같은 다른 행사를 찾거나, 글자를 읽을 수 없는 스캔 PDF의 인용을 확인하지 못할 수 있습니다.
- 입력한 논문 정보와 조사 기록은 `pubfinder-runs`에 남습니다. 사용료를 계산할 때 Aside 계정 DB에서 이 프로그램이 만든 세션의 기록만 읽습니다.

## 개발

```powershell
python -X utf8 -B -m unittest discover -s tests -t .   # 시험(네트워크·Aside 불필요)
python scripts/build_exe.py                             # dist/에 pubfinder 폴더와 zip 생성(Python 3.11.9)
```

문서: [채택 규칙](docs/adoption-rules.md) · [Aside 연동](docs/aside-interface.md)

## 만든 사람

Seongjin Bae · ETRI Library · <sjbae7@etri.re.kr>
