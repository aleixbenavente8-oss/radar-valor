#!/bin/bash
cd "$(dirname "$0")"
echo "==== $(date) ====" >> actualizacion.log
python3 motor.py >> actualizacion.log 2>&1
