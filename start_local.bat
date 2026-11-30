@echo off
chcp 65001 >nul
title VNExtract - Local CPU Server
cls

echo =====================================================================
echo               VNEXTRACT - LOCAL CPU SERVER (v2.0.0-rc1)
echo =====================================================================
echo.

:: 1. Resource Clamping (Core i3 - 2 Cores)
set OMP_NUM_THREADS=2
set MKL_NUM_THREADS=2
set OPENBLAS_NUM_THREADS=2
set NUMEXPR_NUM_THREADS=2
set VECLIB_MAXIMUM_THREADS=2

:: 2. Check and Free Port 5000
echo [*] Kiem tra cong mang 5000...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :5000 ^| findstr LISTENING') do (
    echo [!] Cong 5000 dang bi chiem boi PID %%a. Dang giai phong...
    taskkill /f /pid %%a >nul 2>&1
)
echo [OK] Cong 5000 san sang.
echo.

:: 3. Locate Python Executable
set PYTHON_EXE=C:\Users\TanPhat\miniconda3\envs\invoice_ocr\python.exe
if not exist "%PYTHON_EXE%" set PYTHON_EXE=C:\Users\TanPhat\AppData\Local\Programs\Python\Python310\python.exe

if not exist "%PYTHON_EXE%" (
    echo [!] Khong tim thay python tai duong dan co dinh, dang thu tim trong PATH...
    where python >nul 2>&1
    if %errorlevel% neq 0 (
        echo [ERROR] Khong tim thay Python! Vui long kiem tra lai moi truong Python 3.10.
        pause
        exit /b 1
    )
    set PYTHON_EXE=python
)

echo [*] Su dung Python: %PYTHON_EXE%
echo [*] Khoi dong Flask Server tai http://127.0.0.1:5000/ ...
echo [*] Tu dong mo trinh duyet sau 3 giay...
echo.

:: 4. Auto-open Browser in Background
start "" cmd /c "timeout /t 3 /nobreak >nul && start http://127.0.0.1:5000/"

:: 5. Launch Web App
cd /d "%~dp0inference\web_app"
"%PYTHON_EXE%" app.py

pause
