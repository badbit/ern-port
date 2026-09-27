"""Generate complete, resumable translation drafts with local OPUS-MT models.

Runtime dependencies are optional and are never imported by the reader.
Existing drafts are preserved. New JSON files are installed using apply_patch.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ernreader.translations import source_hash, source_text

MODELS = {
    "en": {"model": "Helsinki-NLP/opus-mt-es-en",
           "conversion": "michaelfeil/ct2fast-opus-mt-es-en",
           "revision": "437f5ffc6c8544943c685ea405650e0d17cf6098"},
    "fr": {"model": "Helsinki-NLP/opus-mt-es-fr",
           "conversion": "mijuanlo/opus-mt-es-fr-ct2-int8",
           "revision": "84ebdb353ed7ba0000b1413114fbf935a4c4c6a2"},
}
LANGUAGES = tuple(MODELS)

# Preserve examples verbatim; this process must not modify executable code.
CODE = re.compile(
    r"^(?:;|//|/\*|\*/|[{}]|#(?:include|define|if|endif)|"
    r"(?:private |public )?(?:sub|function)\b|end (?:sub|function|if|select)\b|"
    r"(?:dim|const|declare|elseif|endif|goto|gosub)\b|"
    r"(?:mov|lea|xor|push|pop|int|jmp|call|ret|cmp|jnz|jz|je|jne|"
    r"jge|jle|inc|dec|db|dw|dd|org|equ|proc|endp|segment|ends|assume)\b|"
    r"(?:[A-Za-z_$][\w.$]*:)(?:\s*(?:;|$|mov\b|push\b|db\b))|"
    r"@?echo\b|@?rem\b|[A-Za-z]:[\\/]|"
    r"(?:if|for|while|return|printf|fprintf|scanf|void|int|char)\s*\(|"
    r"(?:on|alias)\s+\d*:|\.(?:dcc|msg|notice|set)\b|"
    r"/\w+\s+/\w+|select case\b|case\s+|if\s+.*\bthen\b|"
    r"for\s+\w+\s*=|next\s+\w+|do(?:\s+(?:while|until)|$)|"
    r"loop(?:\s|$)|wend$|end$|set\s+\w+\s*=|"
    r"close\s+#|print\s+#|open\s+.*\bfor\b|on error\b|"
    r"(?:setattr|filecopy|chdir|mkdir|rmdir|redim|randomize)\b|"
    r"kill\s+\"|with\s+[A-Za-z_][\w.]*\s*(?:'.*)?$|"
    r"end with\b|"
    r"<[!/]?(?:html|body|head|script|a|img|p|font|table)\b)", re.I,
)
SPEAKER = re.compile(r"^\s*(?:[A-Z?]{1,8}[>:]|<[\w\-]+>)\s*")
LIST_ITEM = re.compile(r"^(\s*(?:\d+[.)]|[-*•])\s+)")
ASSIGNMENT = re.compile(r'^(\s*[A-Za-z_][\w.$()]*\s*=\s*)(.*)$')
PROTECTED = re.compile(
    r"\bEl (?:Radiactivo News|Radioactivo News|Radiaktivo Newz|Radiactivo Newz|Radiaktivo News)\b|"
    r"\b(?:BadBit|DJ-HELL|Habit0|Limbo|ACIDBOY|Karnevil9|Visual Basic|Windows|Microsoft|Linux|MS-DOS|UNIX|Macintosh|OS/2)\b|"
    r"\bCrypt\s*-\s*o(?:\s*-\s*|\s+)Text\b|"
    r"(?:https?://|ftp://|www\.)[^\s<>\"']*[\w/#=&%\-]|"
    r"[\w.+\-]+@[\w.\-]+\.[A-Za-z]{2,}|"
    r"[A-Za-z]:\\[^\s\"<>]+|"
    r"\b[\w.\-]+\.(?:exe|com|bat|dll|ini|asm|zip|arj|txt|sys|vbs|bas|frm|frx|vbp|"
    r"html?|bmp|gif|jpe?g|png|ico|pdf|doc|rtf|pas|js|pl|c|h)\b|"
    r"\b\d+(?:[.,:/\-]\d+)*\b", re.I,
)


@dataclass(frozen=True)
class Part:
    text: str
    translate: bool = False


def literal_line(line: str) -> bool:
    value = line.strip()
    if not value:
        return True
    if CODE.search(value) or value.endswith(";"):
        return True
    if '\x03' in value:
        return True
    assignment = ASSIGNMENT.match(value)
    if assignment:
        rhs = assignment[2].strip()
        if (re.match(r'(?:\"|\d|(?:True|False)\b|[\w.]+\s*\()', rhs, re.I)
                or re.fullmatch(r'[\w.$]+(?:\s*[+\-*/&]\s*[\w.$]+)*', rhs)):
            return True
    if PROTECTED.fullmatch(value):
        return True
    if re.search(r"(?:[A-Za-z]{1,4}-){5,}", value):
        return True
    if re.search(r"\S\s{10,}\S", value) and all(len(w.strip('-')) <= 3 for w in value.split()):
        return True
    letters = sum(ch.isalpha() for ch in value)
    marks = sum(not ch.isalnum() and not ch.isspace() for ch in value)
    # ASCII pictures, separators, numeric dumps and notation.
    return letters == 0 or (marks > letters and marks >= 5)


def split_prose(text: str, max_chars: int = 500) -> list[Part]:
    """Bound input passages at sentence/word boundaries, without losing text."""
    parts = []
    sentences = re.split(r"(?<=[.!?])\s+(?=[¿¡\"'A-ZÁÉÍÓÚÑ])", text)
    if len(sentences) > 1:
        for index, sentence in enumerate(sentences):
            if index:
                parts.append(Part(" "))
            parts.extend(split_prose(sentence, max_chars))
        return parts
    while len(text) > max_chars:
        candidates = [m.end() for m in re.finditer(r"[.!?]\s+", text[:max_chars])]
        cut = candidates[-1] if candidates and candidates[-1] > max_chars // 3 else text.rfind(" ", 0, max_chars)
        if cut <= 0:
            cut = max_chars
        head, text = text[:cut], text[cut:]
        trailing = re.search(r"\s*$", head).group()
        body = head[:len(head) - len(trailing)] if trailing else head
        if body:
            parts.append(Part(body, True))
        if trailing:
            parts.append(Part(trailing))
        leading = re.match(r"\s*", text).group()
        if leading:
            parts.append(Part(leading))
            text = text[len(leading):]
    if text:
        parts.append(Part(text, True))
    return parts


def segment(text: str) -> list[Part]:
    """Translate prose paragraphs; retain structural lines and code exactly."""
    result, paragraph = [], []

    def flush():
        if not paragraph:
            return
        indent = re.match(r"\s*", paragraph[0].rstrip("\r\n")).group()
        prose = " ".join(line.strip() for line in paragraph)
        result.append(Part(indent))
        result.extend(split_prose(prose))
        if paragraph[-1].endswith("\n"):
            result.append(Part("\n"))
        paragraph.clear()

    for line in text.splitlines(keepends=True):
        if literal_line(line):
            flush()
            result.append(Part(line))
            continue
        prefix_match = SPEAKER.match(line) or LIST_ITEM.match(line)
        assignment = ASSIGNMENT.match(line.rstrip('\r\n'))
        if assignment:
            flush()
            result.append(Part(assignment[1]))
            paragraph.append(assignment[2] + ('\n' if line.endswith('\n') else ''))
            continue
        if prefix_match:
            flush()
            prefix = prefix_match.group()
            result.append(Part(prefix))
            paragraph.append(line[len(prefix):])
            continue
        value = line.rstrip("\r\n")
        # Translate headings inside simple boxes while retaining their borders.
        box = re.match(r"^(\s*\|\s*)(.*?)(\s*\|\s*)$", value)
        if box:
            flush()
            result.append(Part(box[1]))
            result.extend(split_prose(box[2]))
            result.append(Part(box[3] + ("\n" if line.endswith("\n") else "")))
            continue
        # Keep table columns separate; code and numeric cells remain literal.
        columns = re.split(r"(\s{3,})", value.strip())
        if len(columns) >= 5:
            flush()
            result.append(Part(value[:len(value) - len(value.lstrip())]))
            for cell in columns:
                if cell.isspace() or literal_line(cell):
                    result.append(Part(cell))
                else:
                    result.extend(split_prose(cell))
            if line.endswith("\n"):
                result.append(Part("\n"))
            continue
        paragraph.append(line)
    flush()
    return result


def mask(text):
    values = []
    def replace(match):
        values.append(match.group())
        return f"ZXQ{len(values) - 1}QXZ"
    return PROTECTED.sub(replace, text), values


def unmask(text, values):
    for index, value in enumerate(values):
        pattern = re.compile(rf"Z\s*X\s*Q\s*{index}\s*Q\s*X\s*Z", re.I)
        if len(pattern.findall(text)) != 1:
            raise ValueError("Translation did not preserve a protected token")
        text = pattern.sub(lambda _: value, text)
    if re.search(r"Z\s*X\s*Q", text, re.I):
        raise ValueError("Translation contains an unexpected placeholder")
    return text


def literals_preserved(source, target):
    expected = Counter(PROTECTED.findall(source))
    actual = Counter(PROTECTED.findall(target))
    return all(actual[token] >= count for token, count in expected.items())


class LocalTranslator:
    def __init__(self, model_dir, cache_path, threads, batch_size, model_subdirs=None):
        import ctranslate2
        import sentencepiece
        model_subdirs = model_subdirs or {language: language for language in LANGUAGES}
        self.tokenizers = {
            language: (sentencepiece.SentencePieceProcessor(model_file=str(model_dir / subdir / "source.spm")),
                       sentencepiece.SentencePieceProcessor(model_file=str(model_dir / subdir / "target.spm")))
            for language, subdir in model_subdirs.items()
        }
        self.models = {
            language: ctranslate2.Translator(str(model_dir / subdir), device="cpu", compute_type="int8", intra_threads=threads)
            for language, subdir in model_subdirs.items()
        }
        self.cache = sqlite3.connect(cache_path, timeout=30)
        self.cache.execute("CREATE TABLE IF NOT EXISTS translations (language TEXT, source TEXT, target TEXT NOT NULL, PRIMARY KEY(language, source))")
        self.batch_size = batch_size
        self.generated = 0

    def cached(self, language, text):
        row = self.cache.execute("SELECT target FROM translations WHERE language=? AND source=?", (language, text)).fetchone()
        if row and re.search(r'Z\s*X\s*Q', row[0], re.I) and not re.search(r'Z\s*X\s*Q', text, re.I):
            return None
        if row and not literals_preserved(text, row[0]):
            return None
        return row[0] if row else None

    def raw_batch(self, texts, language):
        source_tokenizer, target_tokenizer = self.tokenizers[language]
        sources = [source_tokenizer.encode(text, out_type=str) + ["</s>"] for text in texts]
        if any(len(tokens) > 510 for tokens in sources):
            raise ValueError("Passage exceeds model input limit")
        results = self.models[language].translate_batch(
            sources,
            beam_size=2, max_decoding_length=512, max_input_length=512,
        )
        outputs = []
        for source, result in zip(sources, results):
            tokens = result.hypotheses[0]
            if len(tokens) >= 510:
                retry = self.models[language].translate_batch(
                    [source], beam_size=4, max_decoding_length=512,
                    max_input_length=512, no_repeat_ngram_size=8,
                )[0]
                tokens = retry.hypotheses[0]
                if len(tokens) >= 510:
                    raise ValueError("Translation reached decoding limit after retry")
            value = target_tokenizer.decode(tokens).strip()
            if not value:
                raise ValueError("Empty translation")
            outputs.append(value)
        return outputs

    def translate_many(self, texts, language):
        pending = list(dict.fromkeys(text for text in texts if self.cached(language, text) is None))
        for start in range(0, len(pending), self.batch_size):
            group = pending[start:start + self.batch_size]
            # Start with natural text: identifiers give the model useful context.
            # Mask only passages where it actually altered a protected literal.
            outputs = self.raw_batch(group, language)
            cache_rows = []
            for original, output in zip(group, outputs):
                masked_text, protected = mask(original)
                try:
                    if literals_preserved(original, output):
                        restored = output
                    else:
                        masked_output = self.raw_batch([masked_text], language)[0]
                        restored = unmask(masked_output, protected)
                        if not literals_preserved(original, restored):
                            raise ValueError('Translation changed a protected literal boundary')
                except ValueError:
                    # A literal token must never disappear or be silently changed.
                    fragments = re.split(f"({PROTECTED.pattern})", original, flags=re.I)
                    edges = {}
                    for part in fragments:
                        if not part.strip() or literal_line(part):
                            continue
                        lead = re.match(r'^\W*', part).group()
                        tail = re.search(r'\W*$', part).group()
                        core = part[len(lead):len(part) - len(tail)] if tail else part[len(lead):]
                        edges[part] = (lead, core, tail)
                    prose = [edges[part][1] for part in fragments if part in edges]
                    translated = iter(self.raw_batch(prose, language)) if prose else iter(())
                    restored_parts = []
                    for part in fragments:
                        if not part.strip() or literal_line(part):
                            restored_parts.append(part)
                        else:
                            lead, _, tail = edges[part]
                            restored_parts.append(lead + next(translated) + tail)
                    restored = "".join(restored_parts)
                    if not literals_preserved(original, restored):
                        raise ValueError(f'Could not preserve literals in {original!r}')
                cache_rows.append((language, original, restored))
                self.generated += 1
            self.cache.executemany("INSERT OR REPLACE INTO translations VALUES(?,?,?)", cache_rows)
            self.cache.commit()
            print(json.dumps({"event": "batch", "language": language, "done": start + len(group), "total": len(pending), "cached_segments": self.generated}), flush=True)
        return [self.cached(language, text) for text in texts]


def apply_record(path, record):
    content = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    patch = "*** Begin Patch\n*** Add File: " + str(path) + "\n"
    patch += "".join("+" + line + "\n" for line in content.splitlines())
    patch += "*** End Patch\n"
    subprocess.run(["apply_patch", patch], check=True, stdout=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--issue", action="append")
    parser.add_argument("--form", action="append")
    parser.add_argument("--language", choices=tuple(LANGUAGES), action="append")
    parser.add_argument("--refresh-generated", action="store_true",
                        help="Replace unreviewed locally generated drafts; preserve manual/reviewed records")
    args = parser.parse_args()
    translator = LocalTranslator(args.model, args.cache, args.threads, args.batch_size)
    start_time = time.monotonic()
    completed = Counter()
    for folder in sorted(args.data.resolve().glob("ERNSC*")):
        if args.issue and folder.name not in args.issue:
            continue
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        for form_name, form in manifest["forms"].items():
            if args.form and form_name not in args.form:
                continue
            original = source_text(folder, form_name)
            if not original.strip():
                continue
            parts = segment(original)
            for language in args.language or LANGUAGES:
                path = folder / "translations" / language / (form_name + ".json")
                if path.exists():
                    record = json.loads(path.read_text(encoding="utf-8"))
                    if record.get("source_sha256") != source_hash(original):
                        raise ValueError(f"Existing draft is stale: {path}")
                    if not (args.refresh_generated and record.get('status') == 'draft'
                            and not record.get('generation', {}).get('editorial_changes')
                            and record.get('generation', {}).get('method') == 'local-int8'):
                        completed[language] += 1
                        continue
                title = form.get("caption") or form_name
                requests = [title] + [part.text for part in parts if part.translate]
                translations = translator.translate_many(requests, language)
                target_title = translations[0]
                prose = iter(translations[1:])
                text = "".join(next(prose) if part.translate else part.text for part in parts)
                protected_count = sum(len(part.text) for part in parts if not part.translate and part.text.strip())
                record = {
                    "form": form_name, "title": target_title, "status": "draft",
                    "source_sha256": source_hash(original), "text": text,
                    "notes": "Borrador de traducción automática local, directamente del español. "
                    "Pendiente de revisión editorial: jerga mexicana, humor, erratas, nombres propios "
                    "y términos técnicos. Se conservan literalmente los bloques detectados de código "
                    "y arte ASCII, así como direcciones, archivos y cifras. No se actualizan los hechos históricos.",
                    "generation": {**MODELS[language],
                                   "source_language": "es", "target_language": language,
                                   "method": "local-int8", "translated_segments": len(translations) - 1,
                                   "pipeline_version": 2,
                                   "preserved_characters": protected_count},
                }
                apply_record(path, record)
                completed[language] += 1
                print(json.dumps({"event": "article", "issue": folder.name, "form": form_name,
                                  "language": language, "completed": dict(completed),
                                  "elapsed_seconds": round(time.monotonic() - start_time)}), flush=True)
    print(json.dumps({"event": "complete", "completed": dict(completed)}), flush=True)


if __name__ == "__main__":
    main()
