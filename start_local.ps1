# Set console encoding to UTF-8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Host.UI.RawUI.WindowTitle = "VNExtract - Local CPU Server"

Clear-Host
Write-Host "=====================================================================" -ForegroundColor Cyan
Write-Host "              VNEXTRACT - LOCAL CPU SERVER (v2.0.0-rc1)" -ForegroundColor Cyan
Write-Host "=====================================================================" -ForegroundColor Cyan
Write-Host ""

# 1. Resource Clamping (Core i3 - 2 Cores)
$env:OMP_NUM_THREADS = "2"
$env:MKL_NUM_THREADS = "2"
$env:OPENBLAS_NUM_THREADS = "2"
$env:NUMEXPR_NUM_THREADS = "2"
$env:VECLIB_MAXIMUM_THREADS = "2"

# 2. Check and Free Port 5000
Write-Host "[*] Kiểm tra cổng mạng 5000..." -ForegroundColor Yellow
$conns = Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue
if ($conns) {
    foreach ($c in $conns) {
        Write-Host "[!] Đang giải phóng PID $($c.OwningProcess) đang chiếm cổng 5000..." -ForegroundColor Red
        Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
    }
}
Write-Host "[OK] Cổng 5000 đã sẵn sàng.`n" -ForegroundColor Green

# 3. Locate Python Executable
$pythonPath = "C:\Users\TanPhat\miniconda3\envs\invoice_ocr\python.exe"
if (-not (Test-Path $pythonPath)) {
    $pythonPath = "C:\Users\TanPhat\AppData\Local\Programs\Python\Python310\python.exe"
}
if (-not (Test-Path $pythonPath)) {
    Write-Host "[!] Không tìm thấy Python 3.10 tại đường dẫn cố định, đang tìm trong PATH..." -ForegroundColor Yellow
    $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pythonCmd) {
        Write-Host "[ERROR] Không tìm thấy Python! Vui lòng kiểm tra lại môi trường Python 3.10." -ForegroundColor Red
        Read-Host "Nhấn Enter để thoát..."
        exit 1
    }
    $pythonPath = "python"
}

Write-Host "[*] Sử dụng Python: $pythonPath" -ForegroundColor Gray
Write-Host "[*] Khởi động Flask Server tại http://127.0.0.1:5000/ ..." -ForegroundColor Cyan
Write-Host "[*] Tự động mở trình duyệt sau 3 giây...`n" -ForegroundColor Gray

# 4. Auto-open Browser in Background
Start-Job -ScriptBlock {
    Start-Sleep -Seconds 3
    Start-Process "http://127.0.0.1:5000/"
} | Out-Null

# 5. Launch Web App
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location "$scriptDir\inference\web_app"
& $pythonPath app.py
