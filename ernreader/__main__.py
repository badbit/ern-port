"""Entry point: ``python -m ernreader [--data DIR]`` opens the launcher."""

from __future__ import annotations

import argparse
from importlib import resources
import math
import os
from pathlib import Path
import sys


def _scale_arg(value):
    """argparse type for --scale: 'auto' or a finite positive number."""
    if value == "auto":
        return value
    try:
        factor = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"escala inválida {value!r}: usa 'auto' o un número, p. ej. 1.5")
    if not math.isfinite(factor) or factor <= 0:
        raise argparse.ArgumentTypeError(
            f"escala inválida {value!r}: debe ser un número finito positivo")
    return value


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
    parser.add_argument("--scale", default="auto", type=_scale_arg,
                        help="Factor de escalado de la interfaz (p. ej. 2 "
                             "para pantallas HiDPI) o 'auto' para detectarlo "
                             "del display (por defecto: auto)")
    parser.add_argument("--no-restore", action="store_true",
                        help="No ofrecer restaurar la última sesión de "
                             "lectura")
    args = parser.parse_args(argv)

    data_dir = os.path.abspath(args.data) if args.data else default_data_dir()
    if not os.path.isdir(data_dir):
        print(f"[ernreader] aviso: no existe el directorio de datos "
              f"{data_dir!r}; se mostrará el lanzador vacío.", file=sys.stderr)

    # Imported lazily, after argparse: importing tkinter at module load made
    # even `--help` crash on systems without Tk/DISPLAY.
    from .launcher import Launcher

    app = Launcher(data_dir, scale=args.scale, restore=not args.no_restore)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
