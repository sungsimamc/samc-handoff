# 수집기(collector.py)를 띄우고, 처치실 화면을 Chrome 키오스크로 연다.
# 계속 켜져 있으면서 2분마다 수집기가 살아 있는지 확인하고, 꺼졌으면 다시 실행한다.
# 켤 때와 30분마다 update.ps1로 GitHub의 새 버전을 확인한다 (바뀐 파일은 수집기·화면이 스스로 다시 읽음).
# 키오스크 화면 닫기: Alt+F4
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$cfg = Get-Content (Join-Path $here 'config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$url = "http://$($cfg.host):$($cfg.port)/"
$py = (Get-Content (Join-Path $here 'python_path.txt') -Raw).Trim()
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }
$pause = Join-Path $here 'data\pause'
$ps = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"

function Get-Collector {
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -like '*collector.py*' -and $_.CommandLine -notlike '*--login*' }
}
function Start-Collector {
    if (Test-Path $pause) { return }
    if (-not (Get-Collector)) {
        Start-Process -FilePath $pyw -ArgumentList "`"$here\collector.py`"" -WorkingDirectory $here -WindowStyle Hidden
    }
}
function Start-Kiosk {
    $kp = Join-Path $here 'kiosk-profile'
    $running = Get-CimInstance Win32_Process -Filter "Name = 'chrome.exe'" | Where-Object { $_.CommandLine -like "*$kp*" }
    if ($running) { return }
    $chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe", "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    Start-Process -FilePath $chrome -ArgumentList @("--kiosk", "--app=$url", "--user-data-dir=`"$kp`"", "--no-first-run", "--disable-session-crashed-bubble", "--overscroll-history-navigation=0", "--disable-pinch", "--noerrdialogs")
}
# 업데이트 확인. 반환값 3 = start.ps1 자체가 바뀜 → 새 start.ps1로 다시 시작해야 함
function Invoke-Update {
    $u = Join-Path $here 'update.ps1'
    if (-not (Test-Path $u) -or (Test-Path $pause)) { return 0 }
    $p = Start-Process -FilePath $ps -ArgumentList "-ExecutionPolicy Bypass -WindowStyle Hidden -File `"$u`"" -WorkingDirectory $here -WindowStyle Hidden -PassThru -Wait
    return $p.ExitCode
}
function Restart-Self {
    Start-Process -FilePath $ps -ArgumentList "-ExecutionPolicy Bypass -WindowStyle Hidden -File `"$here\start.ps1`"" -WorkingDirectory $here -WindowStyle Hidden
    exit
}

if ((Invoke-Update) -eq 3) { Restart-Self }
Start-Collector
for ($i = 0; $i -lt 30; $i++) {
    try { Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep -Seconds 1 }
}
Start-Kiosk

# 감시는 하나만: 이미 다른 start.ps1이 감시 중이면 여기서 끝낸다.
$mutex = New-Object System.Threading.Mutex($false, 'SAMC_Inpatient_Dashboard_Watch')
if (-not $mutex.WaitOne(0)) { exit }
$selfFile = Join-Path $here 'start.ps1'
$selfTime = (Get-Item $selfFile).LastWriteTimeUtc
$n = 0
while ($true) {
    Start-Sleep -Seconds 120
    Start-Collector
    $n++
    if ($n % 15 -eq 0) { $null = Invoke-Update }   # 30분마다
    # start.ps1이 바뀌었으면(업데이트 등) 감시를 새 파일로 넘긴다
    if ((Get-Item $selfFile).LastWriteTimeUtc -ne $selfTime) {
        $mutex.ReleaseMutex(); $mutex.Dispose()
        Restart-Self
    }
}
