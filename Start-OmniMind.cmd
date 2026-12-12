@echo off
setlocal
cd /d "%~dp0"
set "OMP_NUM_THREADS=4"
set "MKL_NUM_THREADS=4"
set "OPENBLAS_NUM_THREADS=1"
set "PYTHONUTF8=1"
set "MODE=-OpenBrowser"
if /i "%~1"=="--check" set "MODE=-CheckOnly"
if not exist ".venv-neural\Scripts\python.exe" goto lightweight
if not exist "models\embeddinggemma-2\model.safetensors" goto lightweight
set "AUDIO="
if exist "models\whisper-tiny\model.bin" set "AUDIO=-WhisperPath models\whisper-tiny"
echo Starting the local neural library with EmbeddingGemma 2 and OCR.
powershell.exe -NoLogo -NoProfile -File "scripts\start-local.ps1" -Environment .venv-neural -GemmaPath models\embeddinggemma-2 -Ocr %AUDIO% %MODE%
goto result
:lightweight
echo Starting the lightweight library. See docs\local.md to enable neural retrieval.
powershell.exe -NoLogo -NoProfile -File "scripts\start-local.ps1" %MODE%
:result
if errorlevel 1 (
  echo Startup failed. See docs\local.md for setup and troubleshooting.
  if /i not "%~1"=="--check" pause
  exit /b 1
)
endlocal
