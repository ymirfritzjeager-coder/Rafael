@echo off
setlocal
set "ROOT=%~dp0"
set "PATH=%ROOT%tools\ffmpeg\bin;%ROOT%.venv-whisper\Scripts;%PATH%"
set "PYTHONUTF8=1"
set "RAFAEL_PORT=8768"
set "OLLAMA_EXE=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
set "OLLAMA_HOST=127.0.0.1:11434"
set "OLLAMA_MODELS=%USERPROFILE%\.ollama\models"
set "OLLAMA_LLM_LIBRARY=cpu_avx2"
set "RAFAEL_OLLAMA_API=http://127.0.0.1:11434/api"
set "RAFAEL_NUM_CTX=4096"
set "RAFAEL_IMAGEGEN_ROOT=%ROOT%"
set "RAFAEL_COMFY_CPU=0"
if not exist "%ROOT%rafael_voice.py" (
  echo No se encuentra rafael_voice.py en %ROOT%
  pause
  exit /b 1
)
if not exist "%OLLAMA_EXE%" (
  echo No se encuentra Ollama en "%OLLAMA_EXE%"
  pause
  exit /b 1
)
curl.exe --silent --fail http://127.0.0.1:11434/api/version >nul 2>&1
if errorlevel 1 start "Rafael Ollama CPU" /min "%OLLAMA_EXE%" serve
set /a OLLAMA_WAIT=0
:wait_ollama
curl.exe --silent --fail http://127.0.0.1:11434/api/version >nul 2>&1
if not errorlevel 1 goto ollama_ready
set /a OLLAMA_WAIT+=1
if %OLLAMA_WAIT% GEQ 30 goto ollama_timeout
ping -n 2 127.0.0.1 >nul
goto wait_ollama
:ollama_timeout
echo Ollama no respondio en 30 segundos. Rafael abrira, pero el chat seguira sin modelo.
echo [ERROR] Ollama no respondio en 127.0.0.1:11434 >> "%ROOT%rafael_voice.log"
:ollama_ready
curl.exe --silent --fail http://127.0.0.1:8768/api/health >nul 2>&1
if errorlevel 1 start "" "%ROOT%.venv-whisper\Scripts\pythonw.exe" "%ROOT%rafael_voice.py"
curl.exe --silent --fail http://127.0.0.1:8769/api/status >nul 2>&1
if errorlevel 1 if exist "%ROOT%rafael_imagegen.py" start "Rafael Imagegen" /min "%ROOT%.venv-whisper\Scripts\python.exe" "%ROOT%rafael_imagegen.py"
ping -n 4 127.0.0.1 >nul
start "" "http://127.0.0.1:8768/?ui=20261125"
endlocal

