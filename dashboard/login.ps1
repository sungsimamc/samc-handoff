# VetSync 로그인 (최초 1회, 또는 화면에 '로그인이 풀렸습니다'가 뜰 때)
# 수집기를 잠시 멈추고 로그인 창을 연다. 로그인 후 창을 닫으면 수집기가 다시 시작된다.
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = (Get-Content (Join-Path $here 'python_path.txt') -Raw).Trim()
$pause = Join-Path $here 'data\pause'
New-Item -ItemType Directory -Force (Join-Path $here 'data') | Out-Null
Set-Content -Path $pause -Value 'login' -Encoding ASCII
try {
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -like '*collector.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
    Write-Host "Chrome 창이 열리면 VetSync에 로그인하고, 입원 목록이 보이면 그 창을 닫아 주세요."
    & $py (Join-Path $here 'collector.py') --login
} finally {
    Remove-Item $pause -Force -ErrorAction SilentlyContinue
}
Write-Host "수집을 다시 시작합니다."
Start-Process -FilePath "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe" -ArgumentList "-ExecutionPolicy Bypass -WindowStyle Hidden -File `"$here\start.ps1`"" -WindowStyle Hidden
Start-Sleep -Seconds 3
