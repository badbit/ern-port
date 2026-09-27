# Control editorial en tres idiomas

## Abrir

En la copia local `traducciones/`, abrir el lector y pulsar **Correcciones**
(también `Ctrl+E`), o arrancar directamente:

```bash
python3 -m ernreader --editor --language es
```

La interfaz admite español, inglés y francés. El catálogo contiene los mismos
245 textos indexados del lector: 735 versiones que revisar. No incluye todos
los rótulos breves de VB ni los textos incrustados en imágenes.

## Corregir y llevar el avance

1. Seleccionar un texto en la lista. Los filtros permiten buscar por título,
   identificador de formulario o número, y limitar por número, idioma y estado.
   El idioma del filtro limita qué columna se consulta, no oculta las pestañas.
2. Elegir una pestaña: **Español**, **English** o **Français**. Editar título,
   texto y notas. Las notas editoriales comienzan vacías; las notas de generación
   de los borradores originales no se sobrescriben.
3. Comparar con el panel **Referencia (sin modificar)**. Su selector permite
   consultar el original español o el borrador base inglés/francés. Las tres
   pestañas de trabajo conservan sus cambios al cambiar de idioma.
4. Guardar con **Guardar cambios / Ctrl+S**. Se guardan juntos los cambios de
   **las tres pestañas del artículo**, no sólo la pestaña visible.
5. Usar **Marcar revisado y guardar** para confirmar la revisión del idioma
   visible. También guarda los demás cambios pendientes del artículo.

Los estados iniciales son **Pendiente** (salvo que un borrador base ya estuviera
revisado). Al modificar el título o texto, pasa a **En revisión**. Las notas
por sí solas no revocan una revisión. **Revisado** requiere una selección explícita
del estado o el botón de confirmación; guardar no aprueba automáticamente.
Los contadores muestran versiones revisadas de cada idioma sobre el total.

La advertencia **Por actualizar** aparece cuando cambia el original, el borrador
base o el español corregido que servía de referencia a la traducción. No se
borra el texto corregido ni su historial, pero deja de contar como revisado.
Comprobarlo y elegir explícitamente su estado —o **Marcar revisado y guardar**—
registra la nueva referencia y elimina la advertencia si la base está al día.
Incluso una corrección al título español requiere comprobar las traducciones.
La detección usa huellas del contenido, no adivina equivalencia semántica.
Los cambios externos en los originales o borradores base se vuelven a leer
al abrir el editor o pulsar **Recargar**.

La interfaz avisa antes de cambiar de artículo, recargar, cerrar el editor o
salir del lector si existen cambios sin guardar. Filtrar la lista **no descarta**
lo que se esté editando; el artículo abierto puede quedar fuera del filtro.
Desactivar **Ajustar líneas** permite desplazarse horizontalmente en el texto y
revisar código, columnas o ASCII. Los campos de texto admiten deshacer con Ctrl+Z.

## Historial y conflictos

Cada guardado crea una revisión con fecha UTC, texto, título, estado, notas y
huellas de referencia. **Historial** muestra las revisiones del idioma visible.
**Cargar esta revisión** la coloca en la pestaña como **En revisión**, sin
guardarla todavía. Al guardar se crea una revisión nueva; no se borran las otras.
Antes del primer guardado se conserva la base en el panel de referencia, pero
todavía no hay revisiones en el historial. Los cambios no guardados no tienen
respaldo automático: guardar con frecuencia.

El guardado del artículo es transaccional: si falla un idioma no se guarda una
parte del artículo. Si otra instancia editó la misma versión, se rechaza el
guardado sin sobrescribirla. El texto que estabas editando permanece en pantalla:
copiarlo antes de pulsar **Recargar** y resolver la diferencia. No hay fusión
automática de correcciones concurrentes.

## Almacenamiento y respaldo

Los textos históricos, los manifiestos y los JSON de traducción base **no se
modifican**. Las versiones corregidas se consultan en este editor; no se publican
ni sustituyen automáticamente los textos del lector ni su búsqueda.

En el checkout, la base está en `correcciones/correcciones.sqlite3` junto a
`data/`. La carpeta `correcciones/` está excluida de Git y del paquete: **un commit
no respalda las correcciones**. La ruta real se muestra al pie de la ventana.
En una instalación del paquete se usa la carpeta de datos del usuario:

- Linux/macOS: `$XDG_DATA_HOME/ernreader/correcciones/`, o
  `~/.local/share/ernreader/correcciones/` si no se configura XDG.
- Windows: `%APPDATA%/ernreader/correcciones/`.

Para elegir una ubicación portátil, compartida o sincronizada:

```bash
python3 -m ernreader --editor --corrections /ruta/a/correcciones
```

**Respaldar cambios** produce una copia SQLite consistente, con todos los textos
corregidos y el historial. Para recuperar sin sobrescribir el trabajo actual:
copiar el respaldo a **otra carpeta**, nombrarlo `correcciones.sqlite3` y abrir
el lector con `--corrections` apuntando a esa carpeta. La colección `data/`
correspondiente también debe estar disponible: el respaldo editorial no la incluye.
Cerrar todas las instancias antes de reemplazar manualmente una base existente.
No sincronizar una base SQLite que esté siendo editada desde dos equipos;
transferir respaldos cerrados o usar una sola instancia escritora por equipo.

**Exportar control CSV** genera una fila por texto e idioma, con número, formulario,
título, estado efectivo, revisión, última modificación y notas. Usa UTF-8 con BOM
para abrirlo en hojas de cálculo. El CSV **no contiene los cuerpos completos de
los artículos ni el historial**: no sustituye al respaldo SQLite. Los estados
del CSV son `pending`, `in_progress`, `reviewed` y `stale`.

Al exportar con cambios pendientes se ofrece guardarlos primero. Si se elige
**No**, se exporta sólo el trabajo ya guardado; lo no guardado permanece en pantalla.
No se permite exportar sobre archivos de `data/` ni reemplazar la base activa.

## Verificación

```bash
python3 -m unittest discover -s tests -p test_editorial.py
ERN_TEST_GUI=1 python3 -m unittest discover -s tests -p test_editorial.py
python3 tools/validate_translations.py
```

La segunda prueba requiere una pantalla o Xvfb. Las pruebas usan bases temporales:
no crean ni alteran las correcciones personales. Cubren guardado en tres idiomas,
historial, respaldo, exportación, progreso, conflictos, referencias desactualizadas
y eventos reales de Tkinter, incluidos guardar y cambiar de selección.
