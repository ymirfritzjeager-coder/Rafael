@echo off
setlocal
set "ROOT=%~dp0"
set "LAUNCH=%ROOT%RafaelVoz.cmd"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "LINK=%STARTUP%\Rafael.lnk"

if not exist "%LAUNCH%" (
  echo No se encuentra RafaelVoz.cmd en %ROOT%
  pause
  exit /b 1
)
if not exist "%STARTUP%" (
  echo No se encuentra la carpeta de Inicio de Windows.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('%LINK%');" ^
  "$s.TargetPath = '%LAUNCH%';" ^
  "$s.WorkingDirectory = '%ROOT%';" ^
  "$s.WindowStyle = 7;" ^
  "$s.Description = 'Arranca Rafael (voz, Ollama e imagenes) al iniciar sesion';" ^
  "$s.Save()"

if errorlevel 1 (
  echo No se pudo crear el acceso directo de inicio.
  pause
  exit /b 1
)

echo Rafael arrancara al iniciar sesion en este usuario.
echo Acceso: %LINK%
echo Para quitarlo, ejecuta QuitarArranque.cmd
pause
endlocal
