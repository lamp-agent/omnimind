@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "OMP_NUM_THREADS=4"
set "MKL_NUM_THREADS=4"
set "OPENBLAS_NUM_THREADS=1"
set "PYTHONUTF8=1"
set "MODE=-OpenBrowser"
set "SOUND="
set "PAGES="
set "IMAGES="
:options
if "%~1"=="" goto profile
if /i "%~1"=="--check" (
  set "MODE=-CheckOnly"
) else if /i "%~1"=="--audio" (
  set "SOUND=-ClapPath models\clap-htsat-unfused -TranslationPath models\opus-mt-zh-en"
) else if /i "%~1"=="--index-pages" (
  set "PAGES=-IndexPages"
) else if /i "%~1"=="--rgb-images" (
  set "IMAGES=-RgbImages"
) else (
  echo Usage: Start-OmniMind.cmd [--check] [--audio] [--index-pages] [--rgb-images]
  exit /b 2
)
shift
goto options
:profile
if not exist ".venv-neural\Scripts\python.exe" goto lightweight
if not exist "models\embeddinggemma-2\model.safetensors" goto lightweight
set "AUDIO="
if exist "models\whisper-tiny\model.bin" set "AUDIO=-WhisperPath models\whisper-tiny"
echo Local neural library: EmbeddingGemma 2 and OCR.
if not exist ".omnimind-gemma-signal\catalog.sqlite3" if exist ".omnimind-local\catalog.sqlite3" (
  echo This profile is empty. Your lightweight library stays in .omnimind-local.
  echo Use scripts\start-local.ps1 to reopen that library.
)
if defined SOUND echo Optional sound search: hybrid CLAP and Chinese query translation.
powershell.exe -NoLogo -NoProfile -File "scripts\start-local.ps1" -Environment .venv-neural -GemmaPath models\embeddinggemma-2 -Ocr %AUDIO% %SOUND% %PAGES% %IMAGES% %MODE%
goto result
:lightweight
if defined IMAGES (
  echo --rgb-images requires .venv-neural and models\embeddinggemma-2. See docs\local.md.
  exit /b 1
)
if defined SOUND (
  echo --audio requires .venv-neural and models\embeddinggemma-2. See docs\local.md.
  exit /b 1
)
echo Local lightweight library. See docs\local.md to enable neural retrieval.
if not exist ".omnimind-local\catalog.sqlite3" if exist ".omnimind-gemma-signal\catalog.sqlite3" (
  echo Neural prerequisites are missing. Your neural library stays in .omnimind-gemma-signal.
  echo This lightweight profile is empty.
)
powershell.exe -NoLogo -NoProfile -File "scripts\start-local.ps1" %PAGES% %MODE%
:result
if errorlevel 1 (
  echo Startup failed. See docs\local.md for setup and troubleshooting.
  if /i not "%MODE%"=="-CheckOnly" pause
  exit /b 1
)
endlocal
