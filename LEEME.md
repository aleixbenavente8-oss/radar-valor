# Cribado por margen de seguridad (PER × BPA normalizado a 5 años)

> **Para tenerlo como app en el móvil o el PC, actualizada sola cada día sin encender tu ordenador, sigue `PUESTA_EN_MARCHA.md`.**
> Lo que viene a continuación es la versión local (opcional), que se ejecuta en tu ordenador.

## Qué hace
- **motor.py** descarga ~650 empresas (S&P 500, Nasdaq-100, IBEX 35, Mercado Continuo, Euro Stoxx 50 y grandes europeas), calcula su valor intrínseco y genera **valoracion.xlsx**.
- **app.py** es la app: ranking por margen de seguridad, pestaña "Vale la pena comprar", filtros y ficha de cada empresa.
- Cada día a las 23:00 se actualizan los precios. Los fundamentales (BPA) se vuelven a descargar cada 7 días, porque solo cambian cuando una empresa presenta resultados.

## Modelo
| Paso | Fórmula |
|---|---|
| BPA normalizado | Media del BPA diluido de los últimos 5 ejercicios |
| PER justo | PER mediano histórico de la empresa, acotado entre 8x y 25x (o un PER fijo, por ejemplo 15x) |
| Valor intrínseco | BPA normalizado × PER justo |
| Margen de seguridad | (Valor − Precio) / Valor |
| **COMPRAR** | Margen ≥ 30 % **y** BPA positivo todos los años **y** BPA de los últimos 12 meses ≥ 70 % del normalizado **y** Deuda/Patrimonio ≤ 2x |

Todos los umbrales se pueden cambiar en la hoja **Parámetros** del Excel (el libro se recalcula solo) y en la barra lateral de la app.

## Instalación (una vez)
1. Instala **Python 3.10 o superior** desde python.org. En Windows, marca la casilla "Add Python to PATH".
2. Abre `motor.py` y en `SEC_EMAIL` pon tu email. La SEC lo exige para dar 5 años exactos de BPA de las empresas de EE. UU.
3. **Windows:** doble clic en `instalar_windows.bat`.
   **Mac:** abre el Terminal en esta carpeta y ejecuta `pip3 install -r requirements.txt`.
4. Haz la primera descarga con `python motor.py`. Tarda unos 10–20 minutos la primera vez; las siguientes, menos de 1 minuto.
   Para una prueba rápida usa `python motor.py --limite 30`.

## Actualización diaria automática
- **Windows:** doble clic en `programar_windows.bat`. Crea una tarea programada cada día a las 23:00.
- **Mac:** ejecuta `./programar_mac.sh` (de lunes a viernes a las 23:00).
- Si el ordenador está apagado a esa hora, pulsa **🔄 Actualizar datos ahora** en la app.
- El registro de cada actualización se guarda en `actualizacion.log`.

## Abrir la app
`abrir_app_windows.bat` o `abrir_app_mac.command`. La app se abre en el navegador (http://localhost:8501).

## Añadir o quitar empresas
- Para añadirlas, edita `universo_extra.csv` (ticker en formato Yahoo: `.MC` Madrid, `.PA` París, `.DE` Fráncfort, `.L` Londres…).
- Las empresas de EE. UU. de los índices se leen solas de Wikipedia.

## Limitaciones (léelas)
- En Europa, Yahoo gratis suele dar **4 ejercicios**, no 5. La columna "Años con BPA" indica cuántos se usan.
- El BPA incluye extraordinarios. En las cíclicas, la media de 5 años puede coincidir con el pico del ciclo. A la banca conviene mirarla también por P/VC.
- Es una herramienta de **cribado**: te dice dónde mirar, no qué comprar. Antes de invertir, revisa las cuentas de cada empresa.
- Si Yahoo cambia su API: `pip install -U yfinance`.
