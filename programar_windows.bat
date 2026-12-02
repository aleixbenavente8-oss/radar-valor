@echo off
cd /d "%~dp0"
schtasks /create /tn "Valoracion margen seguridad" /tr "\"%~dp0actualizar_windows.bat\"" /sc daily /st 23:00 /f
echo.
echo Tarea creada: se actualizara cada dia a las 23:00 (tras el cierre de Wall Street).
echo Si el ordenador esta apagado a esa hora, se actualiza al abrir la app con el boton.
pause
