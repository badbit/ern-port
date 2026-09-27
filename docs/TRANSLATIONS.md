# Traducciones de la colección

La colección contiene 245 textos indexados en once números. Cada texto tiene
un borrador en inglés y otro en francés: 490 archivos JSON. El alcance incluye
los artículos y otros textos largos que el lector ya indexa, como presentaciones,
editoriales y créditos; no incluye todos los rótulos breves de las ventanas VB,
los textos dentro de imágenes ni los mensajes que generan los eventos originales.

Las diez traducciones de la muestra inicial se conservan sin modificación.
Las otras 480 se generan localmente con modelos OPUS-MT. Tanto el inglés como
el francés se traducen directamente del español; no se usa un idioma intermedio.
Cada registro nuevo identifica el modelo, su conversión y la revisión utilizada.
Una pasada adicional identifica conservadoramente los pasajes extensos que ya
estaban en inglés: se conservan en la versión inglesa y se traducen directamente
al francés con OPUS-MT inglés-francés. Esta detección también es preliminar.

| Número | Textos originales | Inglés | Francés |
| --- | ---: | ---: | ---: |
| ERNSC1-1 | 20 | 20 | 20 |
| ERNSC1-2 | 24 | 24 | 24 |
| ERNSC1-3 | 24 | 24 | 24 |
| ERNSC1-4 | 22 | 22 | 22 |
| ERNSC1-5 | 19 | 19 | 19 |
| ERNSC1-6 | 19 | 19 | 19 |
| ERNSC2-1 | 17 | 17 | 17 |
| ERNSC2-2 | 23 | 23 | 23 |
| ERNSC2-3 | 26 | 26 | 26 |
| ERNSC2-4 | 29 | 29 | 29 |
| ERNSC2-5 | 22 | 22 | 22 |
| **Total** | **245** | **245** | **245** |

## Estado editorial

Todos los registros conservan `status: draft`. Son borradores de trabajo y
requieren revisión bilingüe antes de considerarse una edición definitiva.
La traducción automática puede interpretar mal regionalismos, faltas de
ortografía, ironía, nombres propios o frases ambiguas, y puede perder matices.
Las verificaciones estructurales no demuestran equivalencia semántica.

Los textos originales, manifiestos, fuentes VB y comportamientos históricos
permanecen intactos. Los párrafos de prosa se segmentan en pasajes cortos para
evitar truncamientos del modelo. Se conserva el orden de lectura. Los bloques
detectados de código y arte ASCII se dejan literales; direcciones, rutas,
nombres de archivos y cifras se protegen frente a alteraciones del modelo.
Los párrafos traducidos pueden tener una distribución de líneas diferente.
La detección de código y ASCII es heurística y debe revisarse junto con el texto.

Las notas de cada archivo documentan el carácter preliminar. Para revisar un
texto, abrir el botón **Traducciones**, elegir el idioma y el artículo, comparar
ambas columnas, editar su JSON y pulsar **Recargar**. Cambiar el estado a
`reviewed` solamente después de la revisión completa.
Ambas columnas usan una fuente de ancho fijo. Desactivar **Ajustar líneas**
muestra las líneas completas con desplazamiento horizontal, útil para los
ejemplos de código y el arte ASCII.

Para corregir los textos sin editar JSON a mano, el botón **Correcciones** abre
un escritorio de trabajo en los tres idiomas, con estados, notas e historial.
Sus versiones se guardan aparte de estos borradores y de los originales; no
se publican automáticamente. Véase [Control editorial](CORRECTIONS.md).

El selector general traduce la interfaz moderna del lector. Las ventanas
históricas y la búsqueda general siguen trabajando con el original español.
El botón Traducciones permite consultar todos los borradores.

## Verificación

Desde la raíz de esta copia del repositorio:

```bash
python3 tools/validate_translations.py
python3 -m unittest discover -s tests -p test_translation_pipeline.py
ERN_TEST_GUI=1 python3 -m unittest discover -s tests -p test_languages.py
```

La última prueba necesita una pantalla o Xvfb. La validación comprueba cobertura
por número e idioma, JSON legible, estados, notas, huellas SHA-256 actuales,
segmentación completa y conservación de los literales protegidos. No descarga
modelos ni incorpora dependencias a la aplicación.

## Generación reproducible

La generación es una herramienta opcional de preparación editorial, no una
función del lector. Requiere un entorno separado con `ctranslate2` y
`sentencepiece`; no aumenta las dependencias del paquete `ernreader`.

Modelos base: [español a inglés](https://huggingface.co/Helsinki-NLP/opus-mt-es-en)
y [español a francés](https://huggingface.co/Helsinki-NLP/opus-mt-es-fr).
Las conversiones y sus revisiones exactas se indican en `MODELS` dentro de
`tools/translate_collection.py` y en cada borrador generado.

El directorio del modelo debe tener dos subcarpetas, `en/` y `fr/`, con
`model.bin`, `config.json`, el vocabulario compartido, `source.spm` y `target.spm`
de las conversiones correspondientes. Después:

```bash
python3 tools/translate_collection.py \
  --model /ruta/a/modelos \
  --cache /ruta/a/cache.sqlite3
```

Opciones: `--issue ERNSC2-5`, `--form editorial`, `--language fr`, `--threads 6`
y `--batch-size 16`.
La caché permite reanudar el proceso. La herramienta conserva los JSON
existentes y se detiene si alguno tiene una huella desactualizada; no sobrescribe
revisiones editoriales. Los nuevos archivos se crean mediante `apply_patch`,
que debe estar disponible en el entorno de preparación.

`--refresh-generated` permite regenerar solamente los borradores automáticos
sin revisar. Conserva los registros manuales y los marcados como revisados.
También conserva los borradores automáticos que tengan
`generation.editorial_changes: true`, para no perder correcciones parciales.

Para la pasada de citas inglesas, instalar también `langid` en el entorno de
preparación y añadir `en-fr/` al directorio de modelos. La conversión y revisión
se indican en `ENGLISH_MODEL` dentro de `tools/translate_english_quotes.py`:

```bash
python3 tools/translate_english_quotes.py \
  --model /ruta/a/modelos \
  --source-cache /ruta/a/cache.sqlite3 \
  --quote-cache /ruta/a/citas.sqlite3
```

El modelo base de esta pasada es
[OPUS-MT inglés-francés](https://huggingface.co/Helsinki-NLP/opus-mt-en-fr).
También respeta las correcciones editoriales parciales. El procesamiento se
marca en cada registro para evitar repetirlo al reanudar.
