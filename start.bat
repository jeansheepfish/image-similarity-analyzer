@echo off
setlocal

set PYTHON_PATH=D:\Program Files\Tencent\Marvis\Marvis\MarvisAgent\1.0.1100.149\runtime\python311\python.exe
set SCRIPT_DIR=%~dp0

echo ============================================
echo   ImageSimilarity Analyzer v1.0
echo ============================================
echo.

if not exist "%PYTHON_PATH%" (
    echo ERROR: Marvis Python not found
    echo Check path: %PYTHON_PATH%
    pause
    exit /b 1
)

echo Python: %PYTHON_PATH%
"%PYTHON_PATH%" --version
echo.

echo Checking dependencies...
"%PYTHON_PATH%" -c "import cv2; import PIL; import imagehash; import numpy; import skimage; print('All dependencies OK')"
if errorlevel 1 (
    echo Dependencies missing, installing...
    "%PYTHON_PATH%" -m pip install -r requirements.txt
)

echo.
echo Starting GUI...
cd /d "%SCRIPT_DIR%"
"%PYTHON_PATH%" image_similarity_tool.py

pause