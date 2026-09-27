"""Entry point: ``python -m ernreader [--data DIR]`` opens the launcher."""

from __future__ import annotations

import argparse
from importlib import resources
import os
from pathlib import Path
import sys

from .launcher import Launcher


def default_data_dir():
    """Locate bundled issues both in a source checkout and an installed wheel."""
    checkout_data = Path(__file__).resolve().parent.parent / "data"
    if checkout_data.is_dir():
        return str(checkout_data)
    try:
        bundled = resources.files("ernreader_data")
        return os.fspath(bundled)
    except (ModuleNotFoundError, TypeError):
        # Keep the empty-launcher behaviour useful for development builds that
        # intentionally omit the optional content package.
        return os.path.abspath("data")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="ernreader",
        description="Lector Win95 de El Radiaktivo Newz.")
    parser.add_argument("--data", default=None,
                        help="Directorio con los números extraídos "
                             "(por defecto: la colección incluida)")
    parser.add_argument("--scale", default="auto",
                        help="Factor de escalado de la interfaz (p. ej. 2 "
                             "para pantallas HiDPI) o 'auto' para detectarlo "
                             "del display (por defecto: auto)")
    parser.add_argument("--no-restore", action="store_true",
                        help="No ofrecer restaurar la última sesión de "
                             "lectura")
    parser.add_argument("--language", choices=("es", "en", "fr"),
                        help="Idioma de la interfaz: es, en o fr")
    parser.add_argument("--editor", action="store_true",
                        help="Abrir directamente el control de correcciones")
    parser.add_argument("--corrections", default=None,
                        help="Carpeta para los cambios e historial editoriales")
    args = parser.parse_args(argv)

    data_dir = os.path.abspath(args.data) if args.data else default_data_dir()
    if not os.path.isdir(data_dir):
        print(f"[ernreader] aviso: no existe el directorio de datos "
              f"{data_dir!r}; se mostrará el lanzador vacío.", file=sys.stderr)

    app = Launcher(data_dir, scale=args.scale, restore=not args.no_restore,
                   language=args.language, corrections_dir=args.corrections)
    if args.editor:
        app.open_editor()
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
