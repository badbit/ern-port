"""Preserve substantial original English passages in EN; translate them in FR.

Run after translate_collection.py. Requires optional langid and an en-fr model.
The language classifier is conservative and never touches code/ASCII literals.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ernreader.translations import source_text, source_hash
from tools.translate_collection import LocalTranslator, PROTECTED, apply_record, segment

ENGLISH_MODEL = {
    'model': 'Helsinki-NLP/opus-mt-en-fr',
    'conversion': 'michaelfeil/ct2fast-opus-mt-en-fr',
    'revision': '55bcef18761227161433d86b81bbbcd9d813b429',
}


def is_english(text, classifier):
    value = PROTECTED.sub('', text)
    words = re.findall(r"[A-Za-z]+", value.lower())
    common = {'the', 'and', 'with', 'you', 'that', 'is', 'are', 'to', 'of', 'for',
              'in', 'not', 'we', 'can', 'be', 'this', 'it', 'my', 'your', 'will'}
    if len(words) < 6 or sum(word in common for word in words) < 2:
        return False
    language, confidence = classifier.classify(value)
    return language == 'en' and confidence >= 0.99


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path('data'))
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--source-cache', type=Path, required=True)
    parser.add_argument('--quote-cache', type=Path, required=True)
    args = parser.parse_args()
    from langid.langid import LanguageIdentifier, model
    classifier = LanguageIdentifier.from_modelstring(model, norm_probs=True)
    classifier.set_languages(['es', 'en'])
    engine = LocalTranslator(args.model, args.quote_cache, 2, 16, {'fr': 'en-fr'})
    source_cache = sqlite3.connect(args.source_cache)
    checked = changed = passages = 0
    for path in sorted(args.data.resolve().glob('*/translations/*/*.json')):
        record = json.loads(path.read_text(encoding='utf-8'))
        generation = record.get('generation', {})
        if (not generation or generation.get('english_quotations_checked')
                or generation.get('editorial_changes') or record.get('status') != 'draft'):
            continue
        original = source_text(path.parents[2], record['form'])
        if source_hash(original) != record['source_sha256']:
            raise ValueError(f'Stale source: {path}')
        parts = segment(original)
        english = {part.text for part in parts if part.translate and is_english(part.text, classifier)}
        language = path.parent.name
        if english:
            if language == 'en':
                overrides = {text: text for text in english}
            else:
                texts = sorted(english)
                overrides = dict(zip(texts, engine.translate_many(texts, 'fr')))
            output = []
            for part in parts:
                if not part.translate:
                    output.append(part.text)
                elif part.text in overrides:
                    output.append(overrides[part.text])
                else:
                    row = source_cache.execute('SELECT target FROM translations WHERE language=? AND source=?',
                                               (language, part.text)).fetchone()
                    if row is None:
                        raise ValueError(f'Missing cached passage: {path}')
                    output.append(row[0])
            record['text'] = ''.join(output)
            generation['english_quotations'] = sum(part.translate and part.text in english for part in parts)
            if language == 'fr':
                generation['english_quotations_model'] = ENGLISH_MODEL
            record['notes'] += (' Las citas extensas detectadas en inglés se conservan en la versión inglesa '
                                'y se traducen directamente del inglés en la versión francesa; '
                                'la detección del idioma también requiere revisión.')
            changed += 1
            passages += generation['english_quotations']
        generation['english_quotations_checked'] = True
        record['generation'] = generation
        apply_record(path, record)
        checked += 1
    print(json.dumps({'checked': checked, 'changed': changed, 'english_passages': passages}), flush=True)


if __name__ == '__main__':
    main()
