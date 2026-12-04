# Changelog

Notas de cada versión publicada. El workflow de release toma la sección del tag
correspondiente (por ejemplo `## v0.9.0`) y la usa como cuerpo del release en GitHub,
añadiéndole las instrucciones de descarga.

## v0.10.0

**Linux: GTK en lugar de Qt**
- La versión de Linux se reescribió con **GTK 3**, que Linux Mint ya trae instalado. Ya no se descargan ~100 MB de Qt con pip ni se crea un entorno de Python privado: dshot usa el Python del sistema. En CachyOS/Arch se instalan los paquetes GTK de pacman (pequeños).
- Al reinstalar, el instalador ofrece borrar el entorno Qt antiguo (`~/.local/share/dshot/venv`).
- Mismas funciones que antes: selección con asas, rectángulo, flecha, lápiz, texto (con acentos y ñ mediante teclas muertas), color, deshacer, copiar, guardar PNG, OCR en inglés y español, bandeja, inicio con la sesión e instancia única.
- Bandeja: en Cinnamon usa el icono XApp nativo (clic izquierdo captura, clic derecho abre el menú). En KDE Plasma y GNOME usa AppIndicator, que abre el menú con el clic izquierdo (primera opción **Capture**; clic central captura).
- Guardar propone la carpeta de imágenes del usuario en su idioma (p. ej. `~/Imágenes`).
- Nuevo modo **bajo demanda**: `./install.sh --on-demand` instala un lanzador que captura y se cierra al terminar, sin proceso en la bandeja (`dshot --once`).
- El portal de capturas se usa con Gio (ya no hace falta `jeepney`) y da tiempo a que el escritorio pida permiso la primera vez.
- En Wayland, lo copiado (imagen o texto del OCR) sigue disponible después de cerrar dshot si está instalado `wl-clipboard`; el instalador lo añade en sesiones Wayland.
- En Wayland, la capa de selección responde mejor: solo se redibujan las zonas que cambian y la ventana deja de volver a mostrarse una y otra vez.

**Cinnamon en Wayland (Linux Mint)**
- En la sesión Wayland de Cinnamon, dshot dibuja la capa de selección por XWayland, porque Cinnamon Wayland aún no respeta bien la pantalla completa ni el foco de teclado de estas ventanas. La captura sigue pasando por el portal de capturas. `GDK_BACKEND` definido por el usuario siempre tiene prioridad.
- Con **dos o más monitores en Cinnamon 6.6 sobre Wayland**, el portal de capturas solo devolvía el primer monitor, así que la selección salía mal en los demás. Ahí dshot ahora lee cada monitor directamente del compositor de Cinnamon; en otras versiones, o si eso falla, usa el portal como antes. Probado en un Linux Mint real con dos monitores.

## v0.9.1

**Ícono**
- El ícono conserva su forma pero ahora usa una paleta **morada** (degradado violeta en los corchetes y barra central morado oscuro). La variante clara para paneles oscuros (barra de tareas de Windows oscura, panel de Cinnamon/KDE) usa tonos lavanda. Se actualizó en Windows (`dshot.ico`, `dshot-light.ico`), Linux y el README.
- En Linux Mint (Cinnamon), volver a ejecutar `./install.sh` reemplaza el ícono del menú y de la bandeja.

**Atajo Ctrl+Alt+S (Linux)**
- Igual que en Windows, el instalador asigna **Ctrl+Alt+S** a la captura en Cinnamon (Mint) y KDE Plasma, aunque no aceptes reemplazar Impr Pant. Al desinstalar se quita el atajo.

## v0.9.0

**Captura multi-monitor (Windows)**
- Antes solo se capturaba el monitor principal; ahora se abre una ventana de selección en **cada monitor** y puedes arrastrar la región en cualquiera de ellos. La selección se mantiene dentro de un monitor.

**Selección y anotación (Windows y Linux)**
- **8 tiradores** para redimensionar la región.
- Insignia **W × H** en vivo con el tamaño en píxeles.
- **Clic derecho** para limpiar la región (o cerrar la captura si no hay).
- Cursor de cruz y previsualización de la **punta de flecha en vivo** (lo que ves es lo que se exporta).
- En Windows: aviso en la bandeja al copiar texto por OCR y botón Cerrar en rojo al pasar el ratón.

**OCR (Windows)**
- Las capturas pequeñas se **amplían** antes del reconocimiento (mucha mejor precisión en texto de interfaz), un motor por idioma y preparación fuera del hilo de la interfaz.

### Correcciones
- **Windows:** cambiar el color o deshacer mientras se escribe texto ya funciona; el diálogo Guardar ya no queda detrás de otro monitor; selección recortada al monitor; escritura al portapapeles con reintentos; hook de Print Screen más robusto (auto-repeat y Alt+PrtSc).
- **Linux:** el OCR se cancela al cerrar la captura y tiene timeout; el socket de instancia única ya no tiene fugas; el interruptor de "iniciar al login" se revierte si falla; el archivo temporal del portal siempre se borra.

### Rendimiento
- **Linux:** repintado solo de la zona modificada y PNG más ligeros (RGB32).

## v0.8.3 y anteriores

Consulta las páginas de cada release: https://github.com/dani3lsamir/dshot/releases
