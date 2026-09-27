"""Translations for the reader UI; archival issue content stays untouched."""

import json
import os

from . import state

LANGUAGES = {"es": "Español", "en": "English", "fr": "Français"}

# Each row has the same ordering as LANGUAGES.
_MESSAGES = {
    "corrections": ("Correcciones", "Corrections", "Corrections"),
    "editor_all": ("Todos", "All", "Tous"),
    "editor_pending": ("Pendiente", "Pending", "À relire"),
    "editor_in_progress": ("En revisión", "In progress", "En cours"),
    "editor_reviewed": ("Revisado", "Reviewed", "Relu"),
    "editor_stale": ("Por actualizar", "Needs rechecking", "À vérifier"),
    "editor_progress": ("Revisados", "Reviewed", "Relus"),
    "editor_title": ("Título", "Title", "Titre"),
    "editor_issue": ("Número", "Issue", "Numéro"),
    "editor_state": ("Estado", "Status", "État"),
    "editor_reference": ("Referencia (sin modificar)", "Reference (read-only)", "Référence (non modifiée)"),
    "editor_notes": ("Notas de corrección", "Editorial notes", "Notes de correction"),
    "editor_save": ("Guardar cambios · Ctrl+S", "Save changes · Ctrl+S", "Enregistrer · Ctrl+S"),
    "editor_mark": ("Marcar revisado y guardar", "Mark reviewed and save", "Marquer relu et enregistrer"),
    "editor_history": ("Historial", "History", "Historique"),
    "editor_report": ("Exportar control CSV", "Export progress CSV", "Exporter le suivi CSV"),
    "editor_backup": ("Respaldar cambios", "Back up changes", "Sauvegarder les corrections"),
    "editor_dirty": ("Hay cambios sin guardar en este artículo.", "This article has unsaved changes.", "Cet article a des modifications non enregistrées."),
    "editor_saved": ("Cambios guardados. Los originales permanecen intactos.", "Changes saved. Originals remain untouched.", "Corrections enregistrées. Les originaux restent intacts."),
    "editor_no_changes": ("No hay cambios que guardar.", "No changes to save.", "Aucune modification à enregistrer."),
    "editor_confirm": ("¿Guardar los cambios antes de continuar?\nSí: guardar. No: continuar sin guardarlos. Cancelar: seguir editando.", "Save changes before continuing?\nYes: save. No: continue without saving. Cancel: keep editing.", "Enregistrer avant de continuer ?\nOui : enregistrer. Non : continuer sans enregistrer. Annuler : poursuivre la correction."),
    "editor_warning": ("Cambió el texto base o el español corregido. Vuelve a comprobar esta versión y confirma su revisión.", "The base text or corrected Spanish changed. Recheck this version and confirm the review.", "Le texte de base ou l’espagnol corrigé a changé. Vérifiez cette version et confirmez la relecture."),
    "editor_conflict": ("Otra ventana guardó cambios en este artículo. No se sobrescribió nada. Copia tu texto y pulsa Recargar para ver la versión guardada.", "Another editor saved this article. Nothing was overwritten. Copy your text and click Reload to see the saved version.", "Une autre fenêtre a enregistré cet article. Rien n’a été écrasé. Copiez votre texte puis cliquez sur Actualiser."),
    "editor_error": ("No se pudo completar la operación", "Could not complete the operation", "Impossible de terminer l’opération"),
    "editor_empty": ("No hay textos indexados para corregir.", "No indexed texts to edit.", "Aucun texte indexé à corriger."),
    "editor_missing": ("No hay borrador en este idioma; puedes escribirlo aquí.", "No draft in this language; you can write one here.", "Aucun brouillon dans cette langue ; vous pouvez l’écrire ici."),
    "editor_revision": ("Revisión", "Revision", "Révision"),
    "editor_date": ("Guardado (UTC)", "Saved (UTC)", "Enregistré (UTC)"),
    "editor_restore": ("Cargar esta revisión", "Load this revision", "Charger cette révision"),
    "editor_restore_confirm": ("¿Sustituir los cambios sin guardar de esta pestaña por la revisión elegida?", "Replace this tab’s unsaved changes with the selected revision?", "Remplacer les modifications non enregistrées de cet onglet par la révision choisie ?"),
    "editor_restore_hint": ("La revisión se carga como «En revisión». Pulsa Guardar para crear una nueva revisión; el historial anterior no se borra.", "Loaded as In progress. Save to create a new revision; previous history is preserved.", "Chargée comme En cours. Enregistrez pour créer une nouvelle révision ; l’historique est conservé."),
    "editor_no_history": ("Este texto todavía no tiene cambios guardados.", "This text has no saved changes yet.", "Ce texte n’a pas encore de corrections enregistrées."),
    "editor_exported": ("Archivo guardado", "File saved", "Fichier enregistré"),
    "editor_protected": ("Elige una carpeta fuera de data/: los originales y borradores base no se sobrescriben.", "Choose a folder outside data/: originals and base drafts must not be overwritten.", "Choisissez un dossier hors de data/ : les originaux et brouillons de base sont protégés."),
    "editor_close": ("Cerrar", "Close", "Fermer"),
    "translations": ("Traducciones", "Translations", "Traductions"),
    "reload": ("Recargar", "Reload", "Actualiser"),
    "wrap_lines": ("Ajustar líneas", "Wrap lines", "Retour à la ligne"),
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
