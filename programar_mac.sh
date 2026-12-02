#!/bin/bash
# Añade una tarea diaria a las 23:00 (lunes a viernes) en el crontab del usuario
DIR="$(cd "$(dirname "$0")" && pwd)"
chmod +x "$DIR/actualizar_mac.sh"
( crontab -l 2>/dev/null | grep -v actualizar_mac.sh ; echo "0 23 * * 1-5 \"$DIR/actualizar_mac.sh\"" ) | crontab -
echo "Tarea creada: se actualizará de lunes a viernes a las 23:00."
