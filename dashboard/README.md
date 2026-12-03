# 입원 처치 현황 (처치실 터치스크린)

VetSync 입원 차트를 10분마다 읽어서, 처치실 화면에 **주사·투약 누락**, **이번 시간·다음 3시간 투약**, **환자별 이상 바이탈**을 띄웁니다.
여기에 07·12·21시 **인계 보고서의 요점과 우선도**를 출처·작성 시각과 함께 덧붙입니다.
LLM을 부르지 않습니다. Python 프로그램 하나가 수집과 화면 제공을 함께 하며, 차트에 적힌 값과 보고서 내용을 해석 없이 옮깁니다.

## 처치실 PC에 설치 (한 번만)

처치실 PC에는 Google Chrome과 인터넷 연결이 필요합니다. Python이 없으면 `install.ps1`이 winget으로 설치합니다.

1. 시작 메뉴에서 **Windows PowerShell**을 열고, 아래 네 줄을 한꺼번에 붙여 넣어 실행합니다.
   GitHub에서 `update.ps1`을 받아 프로그램 파일을 모두 `C:\samc-dashboard`에 내려받은 뒤 설치를 시작합니다.
   ```powershell
   New-Item -ItemType Directory -Force C:\samc-dashboard | Out-Null; Set-Location C:\samc-dashboard
   [Net.ServicePointManager]::SecurityProtocol = 'Tls12'; Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/sungsimamc/samc-handoff/main/dashboard/update.ps1 -OutFile update.ps1
   powershell -ExecutionPolicy Bypass -File update.ps1
   powershell -ExecutionPolicy Bypass -File install.ps1
   ```
   GitHub를 쓸 수 없으면 `samc-dashboard-install.zip`을 `C:\`에 풀고 그 폴더에서 마지막 줄(`install.ps1`)만 실행해도 됩니다.
   로그인(`profile\`)·기록(`data\`)·비밀번호는 처치실 PC에서 새로 만들어집니다. 설치 뒤에는 자동으로 업데이트됩니다(아래 "업데이트").
3. 바탕화면의 **VetSync 로그인**을 실행합니다. 열린 Chrome 창에서 로그인하고, 입원 목록이 보이면 창을 닫습니다.
   이 로그인은 수집 전용 프로필(`profile\`)에 저장되며, 평소 쓰는 Chrome과는 따로 관리됩니다.
4. 바탕화면의 **입원 현황 시작**을 실행합니다. 화면이 전체 화면(키오스크)으로 뜹니다.
   이후에는 Windows에 로그인할 때마다 자동으로 시작됩니다.

키오스크 화면을 닫으려면 **Alt+F4**를 누릅니다.

## 동작 방식

```
collector.py ─ 10분마다 ─▶ VetSync 입원 명단 + 환자별 오늘 차트 (vetsync_dash.js 주입, 읽기만 함)
     │                     └ 결과를 web/state.json에 저장 (+ data/events.json 변동 기록)
     └ http://127.0.0.1:8765/ 로 web/index.html 제공
Chrome 키오스크 ─ 30초마다 state.json을 다시 읽고, 지연 시간은 현재 시각 기준으로 계속 다시 계산
start.ps1 ─ 2분마다 collector.py가 살아 있는지 확인하고, 꺼졌으면 다시 실행 / 30분마다 update.ps1로 새 버전 확인
```

- **화면 구성:** 왼쪽은 투약표(누락 → 지금 → 다음 3시간), 오른쪽은 입원장입니다. 아래쪽 띠에는 인계 보고서 요점이 12초마다 바뀌어 나옵니다.
- **누락 대상은 주사·투약·혈당 같은 중요 처치만:** 항목명이 `important_rows`(IV·SC·IM·PO·CRI·Po-med·mg/kg·인슐린·수혈·네뷸라이저·혈당 등)에 맞는 줄만 셉니다.
  TPR·관찰·케어 항목은 누락으로 띄우지 않고, 환자 상세에서만 보입니다.
- **누락 판정:** 예정 칸이 지나고 `grace_min`(기본 90분)이 넘도록 완료 표시나 기록이 없는 항목입니다. 최근 `lookback_hours`(기본 6시간) 안의 것만 셉니다.
  화면에는 "몇 시 처치"만 나오고 얼마나 지났는지는 표시하지 않습니다.
  2026-12-03 실제 확인: 10:41에 "10시" 칸 68건이 아직 미완료였습니다(오전 처치 진행 중). 그래서 30분 기준은 너무 빨라 90분으로 시작합니다.
  `data\collector.log`에 수집할 때마다 주사·투약 항목의 미완료 경과시간 분포가 남으니, 며칠 뒤 이 기록을 보고 기준을 조정하세요.
- **입원장 묶음:** 구역 구분 없이 **중환자**(보고서 우선도 빨강), **개**, **대형견**(`large_dog_kg` 이상, 기본 20kg), **고양이**로 나눕니다. 중환자 타일은 크게, 보고서 한 줄 상태와 함께 나옵니다.
- **배뇨·배변 칸:** 입원장 맨 위에 **배뇨 12시간 이상 없음**, **배변 24시간 이상 없음** 칸이 따로 있고, 해당 환자가 없으면 "해당 없음"으로 표시합니다.
  - 차트의 `배뇨…`·`배변…` 줄에 글자가 적힌 칸을 "나왔다"로 봅니다. 정상·설사·혈뇨 등 내용은 구분하지 않습니다.
    글자가 `없음`·`무뇨`·`안쌈`·`X`·`-` 등으로 시작하면 나오지 않은 것으로 봅니다(`elim.none`).
  - 칸이 1시간 단위라서 "10시 칸"은 10:00에 나온 것으로 계산합니다.
  - 24시간을 보려면 전날 차트가 필요해서, 수집기가 하루 한 번 환자마다 **전날 차트도 읽습니다**. 그날 첫 수집은 1분쯤 더 걸리고, 결과는 `data\elim_yday.json`에 보관합니다.
    자정~01시에 읽은 것은 늦게 입력된 기록이 있을 수 있어 01시 이후 한 번 더 읽습니다.
  - 확인 범위는 전날 차트의 첫 기록 시각부터입니다. 오늘 입원한 환자는 오늘 첫 기록부터 셉니다. "기록 없음"은 이 범위 안에 기록이 없다는 뜻입니다.
  - 요도 카테터 등으로 배뇨 줄에 기록하지 않는 환자도 "기록 없음"으로 뜰 수 있습니다.
- **바이탈:** 연속 측정값이 아니라 **몇 시에 잰 값**입니다. 타일에는 `stale_vital_hours`(기본 6시간) 안에 잰 값 중 정상범위 밖인 것만 `혈압 182↑ 10시`처럼 표시합니다.
  `#2 120`처럼 앞에 붙은 `#번호`는 측정 회차·부위 표시로 보고 건너뜁니다.
- **터치:** 환자 타일이나 누락 줄을 누르면 상세가 열립니다(보고서 내용, 주의사항, 바이탈 측정 시점, 오늘 처치 칸). 상세는 90초 뒤 저절로 닫힙니다.
  "확인 중으로 표시"를 누르면 그 누락 항목이 30분 동안 목록에서 빠집니다. 이 표시는 화면에만 적용되고 VetSync에는 아무것도 쓰지 않습니다.
- **경고 띠:** 로그인이 풀렸거나 자료가 20분 넘게 갱신되지 않으면 화면 맨 위에 빨간·주황 띠가 뜹니다.

## 인계 보고서 (07·12·21시)

판단이 필요한 내용은 Python이 만들지 않고, Claude가 07·12·21시에 작성한 **인계 보고서를 그대로 옮겨** 보여 줍니다.
- 인계 사이트(GitHub Pages)에 올라간 암호화본을 내려받아 `report_password.txt`의 비밀번호로 풉니다. 원본 보고서를 따로 복사할 필요가 없습니다.
- **아래쪽 보고서 띠:** 가장 최근 보고서의 핵심 사항을 돌아가며 보여 주고, "요점"을 누르면 전체와 "아침 근무 확인" 또는 "야간 확인" 목록이 열립니다.
- **타일 왼쪽 색 띠:** 보고서 우선도 (빨강 긴급 · 주황 주의 · 노랑 관찰 · 초록 안정 · 회색 보고서에 없음). 빨강이면 중환자 묶음으로 올라갑니다.
- **환자 상세:** 보고서의 한 줄 상태, 다음 근무자 확인, 조건부 지시
- 우선도·확인사항은 최근 12시 보고서를 기준으로 하고, 그 뒤에 나온 07·21시 보고서의 특이사항 환자 내용으로 덮어씁니다.
  환자 매칭은 12시 보고서의 동물번호, 그다음 이름 순서입니다.
- 모든 보고서 내용에는 "07시 보고서 · 07:21 작성"처럼 출처와 시각이 붙습니다. 실시간 값과 섞어 읽지 않도록 하기 위해서입니다.
- 비밀번호 파일이 없거나 보고서를 못 받으면 보고서 칸에 사유가 뜨고, 실시간 현황은 그대로 돌아갑니다.

## 설정 (`config.json`)

| 항목 | 뜻 |
|---|---|
| `interval_min` | 수집 간격(분) |
| `grace_min` / `lookback_hours` | 누락 판정 기준 |
| `important_rows` | 누락을 띄울 중요 처치(주사·투약 등) 항목명 정규식 |
| `ignore_rows` | 아예 뺄 항목명 정규식 (기본: 보류·중단 항목) |
| `vital_rows` | 바이탈로 볼 항목명 (체온·심박·혈압·호흡) |
| `vital_ranges` | 개·고양이 정상범위. **병원 기준에 맞게 확인해 주세요** |
| `critical_priorities` | 중환자 묶음으로 올릴 보고서 우선도 (기본 `["red"]`) |
| `large_dog_kg` | 대형견으로 묶을 체중 기준 (기본 20) |
| `elim` | 배뇨·배변 항목명(`row`)과 기준 시간(`hours`, 기본 12·24), "안 나옴"으로 볼 기록(`none`) |
| `headless` | `false`로 바꾸면 수집용 Chrome 창이 보임 (문제 확인용) |
| `report_index_url` | 인계 사이트 보고서 목록 주소. 비우면 보고서 칸을 쓰지 않음 |

설정을 바꾼 뒤에는 PC를 다시 로그인하거나, 작업 관리자에서 `pythonw`를 종료해 수집기가 다시 뜨게 합니다(2분 안에 자동 재시작).

## 업데이트 (자동, 온라인)

처치실 PC는 **켤 때와 30분마다** GitHub(`sungsimamc/samc-handoff` 저장소의 `dashboard/` 폴더)에서 새 버전이 있는지 확인하고, 있으면 프로그램 파일을 받아 바꿉니다(`update.ps1`). 처치실 PC에서 할 일은 없습니다.

```
이 PC: 파일 수정 → scripts\publish_dashboard.ps1 실행 (바뀐 파일 + manifest.json을 GitHub에 올림, 버전 +1)
처치실 PC: start.ps1 → update.ps1 (30분마다) → manifest.json 버전이 version.json보다 크면
          파일마다 sha256 확인 후 덮어씀 → 수집기·화면이 스스로 새 파일로 다시 시작
```

- 새 버전 올리기(이 PC): `powershell -ExecutionPolicy Bypass -File scripts\publish_dashboard.ps1 -Note "무엇을 바꿨는지"`
- 바뀐 파일이 반영되는 방식:
  - `web\index.html`·`web\logo-mark.png` (화면): 켜져 있는 화면이 30초 안에 저절로 새로고침됩니다.
  - `collector.py`·`vetsync_dash.js`·`config.json` (수집기): 수집기가 20초 안에 알아채고 꺼지며, 2분 안에 `start.ps1` 감시가 새 파일로 다시 띄웁니다.
  - `start.ps1`: 감시가 2분 안에 새 `start.ps1`로 넘어갑니다.
  - Python 패키지 목록(manifest의 `pip`)이 바뀌면 `update.ps1`이 설치까지 합니다.
- 받은 파일 하나라도 sha256이 manifest와 다르면(GitHub 캐시가 아직 옛것 등) 아무것도 바꾸지 않고 30분 뒤 다시 시도합니다.
- 업데이트 기록: 처치실 PC의 `data\update.log`. 지금 버전: `version.json`.
- 바로 받고 싶으면 처치실 PC 폴더에서 `powershell -ExecutionPolicy Bypass -File update.ps1`을 실행합니다.
- **올라가는 파일:** `collector.py`, `vetsync_dash.js`, `config.json`, `start.ps1`, `login.ps1`, `install.ps1`, `update.ps1`, `README.md`, `web\index.html`, `web\logo-mark.png`.
  저장소가 공개라서 `profile\`, `kiosk-profile\`, `data\`, `report_password.txt`, `python_path.txt`, `web\state.json`은 절대 올리지 않고, 업데이트도 이것들을 건드리지 않습니다.
  `publish_dashboard.ps1`은 올리기 전에 비밀번호·토큰이 섞여 있는지 검사합니다.
- `config.json`도 업데이트로 덮어쓰이므로, 설정은 처치실 PC에서 고치지 말고 이 PC에서 고쳐 올립니다.

손으로 바꿀 때는 새 파일을 `C:\samc-dashboard`에 덮어쓰기만 하면 됩니다(다시 설치·로그인 필요 없음).

## 점검

```powershell
python collector.py --once
```
한 번 수집하고 끝납니다. 결과는 `web\state.json`, 기록은 `data\collector.log`에 남습니다.

## 알아 둘 점

- 자정 직후에는 전날 22–23시 예정 칸의 미완료를 보지 못합니다(투약 누락은 오늘 차트만 봄).
- VetSync 화면 구조가 바뀌면 수집이 실패할 수 있습니다. 실패하면 화면에 경고 띠가 뜨고 `data\collector.log`에 원인이 남습니다.
- 환자 정보가 들어 있으므로 이 화면을 인터넷에 공개하지 않습니다. 서버는 그 PC 안(`127.0.0.1`)에서만 열립니다.
- 같은 VetSync 계정으로 여러 PC에서 동시에 접속해도 됩니다(2026-12-03 확인). 인계 보고서 PC의 VetSync 로그인은 그대로 둡니다.
