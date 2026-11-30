@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [HanFlow] Dang tao moi truong ao .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [Loi] Khong tao duoc .venv. Vui long kiem tra da cai Python chua.
        pause
        exit /b 1
    )
    echo [HanFlow] Dang cai dat cac thu vien trong requirements.txt...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [Loi] Cai dat requirements.txt that bai.
        pause
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"
echo [HanFlow] Dang khoi dong FastAPI Backend tai http://localhost:8000 ...
uvicorn main:app --host 0.0.0.0 --port 8000
pause
