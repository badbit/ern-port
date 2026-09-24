"""Translations for the reader UI; archival issue content stays untouched."""

import json
import os

from . import state

LANGUAGES = {"es": "Español", "en": "English", "fr": "Français"}

# Each row has the same ordering as LANGUAGES.
_MESSAGES = {
    "translations": ("Traducciones", "Translations", "Traductions"),
    "reload": ("Recargar", "Reload", "Actualiser"),
    "original": ("Original", "Original", "Original"),
    "translation": ("Traducción", "Translation", "Traduction"),
    "notes": ("Notas de traducción", "Translation notes", "Notes de traduction"),
    "draft": ("Borrador preliminar — pendiente de revisión", "Preliminary draft — awaiting review", "Version préliminaire — à relire"),
    "reviewed": ("Traducción revisada", "Reviewed translation", "Traduction relue"),
    "stale": ("El original cambió: revisar esta traducción", "The source changed: check this translation", "L’original a changé : vérifiez cette traduction"),
    "no_drafts": ("No hay traducciones disponibles en este idioma.", "No translations available in this language.", "Aucune traduction disponible dans cette langue."),
    "collection": ("Colección", "Collection", "Collection"),
    "tagline": ("e-zine hacker mexicana  ·  1998-2000", "Mexican hacker e-zine  ·  1998-2000", "E-zine hacker mexicain  ·  1998-2000"),
    "language": ("Idioma:", "Language:", "Langue :"),
    "select": ("Selecciona un número:", "Select an issue:", "Choisissez un numéro :"),
    "issue": ("Año {year}, Nº {number}", "Year {year}, No. {number}", "Année {year}, Nº {number}"),
    "count": ("{count} número(s) en «{path}»", "{count} issue(s) in “{path}”", "{count} numéro(s) dans « {path} »"),
    "empty": ("Sin números en «{path}»", "No issues in “{path}”", "Aucun numéro dans « {path} »"),
    "missing": ("No se encontraron números.\nGenera data/ con el extractor (Fase 1).", "No issues found.\nGenerate data/ with the extractor (Phase 1).", "Aucun numéro trouvé.\nGénérez data/ avec l’extracteur (phase 1)."),
    "exit": ("Salir", "Exit", "Quitter"),
    "search_button": ("Buscar…", "Search…", "Rechercher…"),
    "continue": ("Continuar donde te quedaste:", "Continue where you left off:", "Reprendre la lecture :"),
    "search_title": ("Buscar en la colección", "Search the collection", "Rechercher dans la collection"),
    "search_label": ("Buscar:", "Search:", "Recherche :"),
    "search": ("Buscar", "Search", "Rechercher"),
    "hint": ("Escribe un término y pulsa Buscar", "Enter a term and click Search", "Saisissez un terme et cliquez sur Rechercher"),
    "result_one": ("{count} resultado", "{count} result", "{count} résultat"),
    "result_many": ("{count} resultados", "{count} results", "{count} résultats"),
}
_MONTHS = {
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(),
    "en": "January February March April May June July August September October November December".split(),
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split(),
}


def tr(key, language="es", **values):
    language = language if language in LANGUAGES else "es"
    return _MESSAGES[key][list(LANGUAGES).index(language)].format(**values)


def translate_date(date, language="es"):
    parts = date.split()
    if language in ("en", "fr") and len(parts) == 2 and parts[0].lower() in _MONTHS["es"]:
        return f'{_MONTHS[language][_MONTHS["es"].index(parts[0].lower())]} {parts[1]}'
    return date


def load_language():
    try:
        with open(os.path.join(state._state_dir(), "preferences.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        language = data.get("language") if isinstance(data, dict) else None
        return language if isinstance(language, str) and language in LANGUAGES else "es"
    except (OSError, ValueError):
        return "es"


def save_language(language):
    if language not in LANGUAGES:
        return
    path = os.path.join(state._state_dir(), "preferences.json")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump({"language": language}, fh)
        os.replace(path + ".tmp", path)
    except OSError as exc:
        state._log(f"could not save language preference: {exc}")
