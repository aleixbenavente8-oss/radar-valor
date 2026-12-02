@echo off
cd /d "%~dp0"
echo ==== %date% %time% ==== >> actualizacion.log
python motor.py >> actualizacion.log 2>&1
