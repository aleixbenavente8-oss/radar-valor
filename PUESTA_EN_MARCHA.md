# Poner en marcha la web-app "Radar de Valor"

Esto es lo que vas a tener, gratis y sin depender de tu ordenador:

- **Un robot** (GitHub Actions) que cada día laborable a las 23:00 descarga los datos, recalcula y genera el Excel.
- **Una web** (GitHub Pages) en `https://TU-USUARIO.github.io/radar-valor` que abres desde el móvil o el PC. Muestra dónde invertir con sus motivos y riesgos, las novedades del día y el botón para descargar el Excel.

## Pasos (unos 10 minutos, una sola vez)

1. **Crea una cuenta** en github.com, si no la tienes.
2. **Crea el repositorio:** botón **New repository**, nombre `radar-valor`, marca **Public** y pulsa **Create repository**.
   El repositorio tiene que ser público porque GitHub Pages es gratis solo con repos públicos. Lo que se publica son datos de mercado, nada personal.
3. **Sube los archivos.** Tienes dos opciones:
   - **Opción A (la fácil): que lo haga Claude.** Conecta GitHub en claude.ai (Ajustes → Conectores → GitHub), dale acceso al repo `radar-valor` y pídeme que lo suba.
   - **Opción B (a mano):**
     1. En el repo, entra en **Add file → Upload files** y arrastra todo el contenido de la carpeta.
     2. La carpeta oculta `.github` no se suele arrastrar. Créala a mano: **Add file → Create new file**, escribe como nombre `.github/workflows/actualizar.yml` y pega el contenido de ese archivo.
4. **Guarda tu email para la SEC:** en **Settings → Secrets and variables → Actions → New repository secret**, pon como nombre `SEC_EMAIL` y como valor tu email.
5. **Activa la web:** en **Settings → Pages → Source: Deploy from a branch**, elige la rama `main` y la carpeta `/docs`, y pulsa **Save**.
6. **Primera actualización:** en la pestaña **Actions**, elige **Actualizar valoración → Run workflow**. La primera vez tarda unos 20–40 minutos; después, solo unos minutos cada noche.
7. **Abre** `https://TU-USUARIO.github.io/radar-valor`. En el móvil, usa **Compartir → Añadir a pantalla de inicio** y te quedará como una app con su icono.

## Día a día
- Abres la app y ves, actualizado desde la noche anterior:
  - **Dónde invertir**: empresas con margen de seguridad ≥ 30 % y que pasan los filtros de calidad, cada una con sus motivos y riesgos.
  - **Novedades**: qué empresas han entrado o salido de la lista de compra.
  - **Vigilar** y el **Ranking completo**, con buscador y filtros.
  - **⬇ Excel del día**, con fórmulas vivas y la hoja de Parámetros.
- Los parámetros (margen mínimo, PER, filtros) se pueden cambiar en ⚙ y se guardan en tu dispositivo.

## Si algo falla
- En **Actions** verás la ejecución en rojo. Abre el registro y pásamelo.
- Yahoo a veces limita las descargas desde servidores en la nube. El robot reintenta, y lo que no consigue bajar se queda con el dato anterior (los fundamentales se guardan 7 días).
- Si Yahoo cambia su API, suele bastar con actualizar `yfinance` (el robot instala siempre la última versión).
