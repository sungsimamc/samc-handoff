# 처치실 PC에서 한 번만 실행:  이 폴더에서  powershell -ExecutionPolicy Bypass -File install.ps1
# 1) Python 확인(없으면 winget으로 설치)  2) playwright 설치  3) 바탕화면·시작프로그램 바로가기 생성
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

function Find-Python {
    $cands = @(
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "C:\Program Files\Python312\python.exe",
        "C:\Program Files\Python313\python.exe",
        "C:\Program Files\Python314\python.exe",
        "C:\Program Files\Python311\python.exe"
    )
    foreach ($c in $cands) { if (Test-Path $c) { return $c } }
    foreach ($c in @('py', 'python')) {
        try {
            $v = & $c -c "import sys;print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $v -and (Test-Path $v) -and ($v -notlike '*WindowsApps*')) { return $v }
        } catch {}
    }
    return $null
}

Write-Host "[1/4] Python 확인"
$py = Find-Python
if (-not $py) {
    Write-Host "  Python이 없어 winget으로 설치합니다 (Python 3.12, 현재 사용자)."
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $py = Find-Python
    if (-not $py) { throw "Python 설치를 확인하지 못했습니다. https://www.python.org 에서 3.12를 설치한 뒤 다시 실행해 주세요." }
}
Write-Host "  $py"
Set-Content -Path (Join-Path $here 'python_path.txt') -Value $py -Encoding ASCII

Write-Host "[2/4] Chrome 확인"
$chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe", "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $chrome) { throw "Google Chrome이 필요합니다. 설치 후 다시 실행해 주세요." }
Write-Host "  $chrome"

Write-Host "[3/4] playwright·cryptography 설치 (설치된 Chrome을 사용하므로 브라우저는 따로 내려받지 않음)"
# 버전을 고정하지 않음: 처치실 PC의 Python 버전(3.11~3.14)에 맞는 최신판이 설치되도록
& $py -m pip install --disable-pip-version-check --upgrade "playwright>=1.48" "cryptography>=43"
if ($LASTEXITCODE -ne 0) { throw "패키지 설치 실패" }

$pwFile = Join-Path $here 'report_password.txt'
if (-not (Test-Path $pwFile)) {
    Write-Host "  인계 보고서를 화면에 띄우려면 인계 사이트 비밀번호가 필요합니다 (건너뛰려면 그냥 Enter)."
    $sec = Read-Host "  인계 사이트 비밀번호" -AsSecureString
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    if ($plain) { [IO.File]::WriteAllText($pwFile, $plain, (New-Object Text.UTF8Encoding($false))); Write-Host "  저장했습니다 (report_password.txt)." }
    else { Write-Host "  건너뜀 — 보고서 없이 실시간 현황만 표시됩니다." }
}

Write-Host "[4/4] 바로가기 만들기"
$ws = New-Object -ComObject WScript.Shell
function New-Link($path, $script, $desc) {
    $l = $ws.CreateShortcut($path)
    $l.TargetPath = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
    $l.Arguments = "-ExecutionPolicy Bypass -WindowStyle Hidden -File `"$here\$script`""
    $l.WorkingDirectory = $here
    $l.Description = $desc
    $l.Save()
}
$desk = [Environment]::GetFolderPath('Desktop')
$startup = [Environment]::GetFolderPath('Startup')
New-Link "$desk\입원 현황 시작.lnk" 'start.ps1' '입원 처치 현황 화면 시작'
New-Link "$startup\입원 현황 시작.lnk" 'start.ps1' 'Windows 로그인 시 입원 처치 현황 자동 시작'
$l = $ws.CreateShortcut("$desk\VetSync 로그인.lnk")
$l.TargetPath = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
$l.Arguments = "-ExecutionPolicy Bypass -File `"$here\login.ps1`""
$l.WorkingDirectory = $here
$l.Save()

Write-Host ""
Write-Host "설치 완료. 다음 순서로 진행하세요:"
Write-Host "  1. 바탕화면 'VetSync 로그인' 실행 → 열린 창에서 로그인 → 입원 목록이 보이면 창 닫기"
Write-Host "  2. 바탕화면 '입원 현황 시작' 실행 (이후에는 Windows 로그인 때 자동 실행)"
