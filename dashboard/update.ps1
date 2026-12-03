# 온라인 업데이트: GitHub(samc-handoff 저장소의 dashboard/ 폴더)에 새 버전이 올라와 있으면 프로그램 파일을 받아 바꾼다.
# start.ps1이 켤 때 한 번, 그 뒤 30분마다 부른다. 손으로 돌려도 된다:  powershell -ExecutionPolicy Bypass -File update.ps1
# 처음 설치: 빈 폴더에 이 파일만 받아서 실행하면 나머지 프로그램 파일을 모두 받는다 (README "처치실 PC에 설치").
#
# - manifest.json의 version이 이 PC의 version.json보다 클 때만 받는다.
# - 파일마다 sha256을 확인하고, 하나라도 다르면(GitHub 캐시가 아직 옛것 등) 아무것도 바꾸지 않고 다음 번에 다시 시도한다.
# - profile\, kiosk-profile\, data\, report_password.txt, python_path.txt, web\state.json은 manifest에 없으므로 건드리지 않는다.
# - 파일을 바꾸기만 하면 된다: collector.py는 자기 파일이 바뀌면 스스로 꺼지고(start.ps1이 2분 안에 다시 켬), 화면은 30초 안에 새로고침된다.
#
# 종료 코드: 0 = 바꿀 것 없음 또는 업데이트 완료, 3 = start.ps1이 바뀜(부른 쪽이 새 start.ps1로 다시 시작해야 함), 1 = 실패(다음에 재시도)
param([string]$Base = 'https://raw.githubusercontent.com/sungsimamc/samc-handoff/main/dashboard')
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$u8 = New-Object Text.UTF8Encoding($false)
$dataDir = Join-Path $here 'data'
New-Item -ItemType Directory -Force $dataDir | Out-Null
$logFile = Join-Path $dataDir 'update.log'
function Write-Log($msg) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg
    try { [IO.File]::AppendAllText($logFile, $line + "`r`n", $u8) } catch {}
    Write-Host $line
}
function Get-Sha($path) { (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLower() }
$ua = @{ 'User-Agent' = 'samc-dashboard-updater' }

try {
    $stamp = [DateTime]::UtcNow.Ticks
    $raw = (Invoke-WebRequest -UseBasicParsing -Uri "$Base/manifest.json?t=$stamp" -Headers $ua -TimeoutSec 20).Content
    if ($raw -is [byte[]]) { $raw = $u8.GetString($raw) }
    $m = $raw | ConvertFrom-Json
    $verFile = Join-Path $here 'version.json'
    $cur = 0; $curPip = ''
    if (Test-Path $verFile) {
        $v = [IO.File]::ReadAllText($verFile, [Text.Encoding]::UTF8) | ConvertFrom-Json
        $cur = [int]$v.version; $curPip = (@($v.pip) -join ' ')
    }
    if ([int]$m.version -le $cur) { exit 0 }

    # 1) 받아서 확인 (아직 아무것도 바꾸지 않음)
    $stage = Join-Path $dataDir 'update-stage'
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
    New-Item -ItemType Directory -Force $stage | Out-Null
    $changed = @()
    foreach ($f in $m.files) {
        $rel = [string]$f.path
        if ($rel -match '\.\.|^[\\/]|:' -or $rel -match '^(profile|kiosk-profile|data)[\\/]' -or $rel -in @('report_password.txt', 'python_path.txt', 'web/state.json')) {
            throw "manifest에 허용되지 않는 경로: $rel"
        }
        $target = Join-Path $here ($rel -replace '/', '\')
        if ((Test-Path $target) -and (Get-Sha $target) -eq $f.sha256) { continue }
        $tmp = Join-Path $stage ($rel -replace '[\\/]', '__')
        Invoke-WebRequest -UseBasicParsing -Uri "$Base/$rel`?t=$stamp" -Headers $ua -TimeoutSec 60 -OutFile $tmp
        if ((Get-Sha $tmp) -ne $f.sha256) { throw "$rel 내용이 manifest와 다름 (GitHub 캐시가 아직 갱신 전일 수 있음 — 다음에 재시도)" }
        $changed += [pscustomobject]@{ rel = $rel; tmp = $tmp; target = $target }
    }

    # 2) Python 패키지가 바뀌었으면 설치
    # 처음 설치(빈 폴더)일 때는 python_path.txt가 아직 없다 → 패키지는 이어서 실행하는 install.ps1이 설치
    $newPip = (@($m.pip) -join ' ')
    if ($newPip -and $newPip -ne $curPip -and (Test-Path (Join-Path $here 'python_path.txt'))) {
        $py = ([IO.File]::ReadAllText((Join-Path $here 'python_path.txt'))).Trim()
        Write-Log "패키지 설치: $newPip"
        # --upgrade 없이: 조건을 이미 만족하는 패키지는 그대로 둔다 (갑작스런 판올림 방지)
        & $py -m pip install --disable-pip-version-check @($m.pip) | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "패키지 설치 실패: $newPip" }
    }

    # 3) 바꾸기
    foreach ($c in $changed) {
        New-Item -ItemType Directory -Force (Split-Path $c.target) | Out-Null
        Copy-Item -LiteralPath $c.tmp -Destination $c.target -Force
    }
    [IO.File]::WriteAllText($verFile, $raw, $u8)
    Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
    $names = if ($changed) { ($changed.rel -join ', ') } else { '(파일 변경 없음)' }
    Write-Log "업데이트 v$cur → v$($m.version): $names"
    if ($changed.rel -contains 'start.ps1') { exit 3 }
    exit 0
} catch {
    Write-Log "업데이트 실패: $($_.Exception.Message)"
    exit 1
}
