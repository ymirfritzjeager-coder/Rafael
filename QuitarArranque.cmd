@echo off
setlocal
set "LINK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Rafael.lnk"
if exist "%LINK%" (
  del "%LINK%"
  echo Arranque automatico de Rafael desactivado.
) else (
  echo Rafael no estaba en el inicio de Windows.
)
pause
endlocal
