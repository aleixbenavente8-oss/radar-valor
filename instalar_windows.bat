@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt
echo.
echo Instalado. Ahora ejecuta: python motor.py   (primera descarga, unos minutos)
pause
