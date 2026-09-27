"""Check complete bilingual coverage, source hashes and preserved literals."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ernreader.translations import source_hash, source_text
from tools.translate_collection import PROTECTED, segment


def validate(data_dir):
    errors, summary = [], {}
    for folder in sorted(data_dir.glob('ERNSC*')):
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        sources = {form: source_text(folder, form) for form in manifest['forms']}
        sources = {form: text for form, text in sources.items() if text.strip()}
        counts = {'source_texts': len(sources), 'en': 0, 'fr': 0, 'reviewed': 0}
        for language in ('en', 'fr'):
            paths = {path.stem: path for path in (folder / 'translations' / language).glob('*.json')}
            for missing in sources.keys() - paths.keys():
                errors.append(f'{folder.name}/{language}/{missing}: missing translation')
            for extra in paths.keys() - sources.keys():
                errors.append(f'{folder.name}/{language}/{extra}: unknown source')
            for form in sources.keys() & paths.keys():
                path, original = paths[form], sources[form]
                label = f'{folder.name}/{language}/{form}'
                try:
                    record = json.loads(path.read_text(encoding='utf-8'))
                    assert record['form'] == form, 'form mismatch'
                    assert record['source_sha256'] == source_hash(original), 'stale original'
                    assert record['status'] in ('draft', 'reviewed'), 'invalid status'
                    assert record['title'].strip(), 'empty title'
                    assert record['text'].strip(), 'empty translation'
                    assert record['notes'].strip(), 'missing editorial notes'
                    if 'generation' in record:
                        parts = segment(original)
                        assert record['generation']['translated_segments'] == sum(part.translate for part in parts), 'incomplete segmentation'
                        # All literal structural lines must remain in original order.
                        offset = 0
                        for part in parts:
                            if part.translate or not part.text.strip():
                                continue
                            position = record['text'].find(part.text, offset)
                            assert position >= 0, 'lost code or ASCII literal'
                            offset = position + len(part.text)
                        protected = Counter(token for part in parts if part.translate for token in PROTECTED.findall(part.text))
                        for token, count in protected.items():
                            assert record['text'].count(token) >= count, f'lost protected token: {token}'
                        assert not re.search(r'Z\s*X\s*Q', record['text'], re.I), 'unresolved token placeholder'
                    counts[language] += 1
                    counts['reviewed'] += record['status'] == 'reviewed'
                except (AssertionError, KeyError, TypeError, ValueError) as exc:
                    errors.append(f'{label}: {exc}')
        summary[folder.name] = counts
    return summary, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path('data'))
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    summary, errors = validate(args.data)
    if args.json:
        print(json.dumps({'issues': summary, 'errors': errors}, ensure_ascii=False, indent=2))
    else:
        for issue, counts in summary.items():
            print(f'{issue}: {counts["source_texts"]} sources; {counts["en"]} EN; {counts["fr"]} FR')
        for error in errors:
            print(error, file=sys.stderr)
        print(f'{len(errors)} translation errors')
    return bool(errors)


if __name__ == '__main__':
    sys.exit(main())
