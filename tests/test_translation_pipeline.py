"""Content preservation checks; no translation models are needed."""
import unittest

from tools.translate_collection import segment, mask, unmask, split_prose, literals_preserved
from tools.translate_english_quotes import is_english


class PreservationTests(unittest.TestCase):
    def test_code_art_and_prose_are_separate(self):
        source = ('Explicación del ejemplo.\n\n'
                  '    mov ax, 1234h ; comentario original\n'
                  '    int 21h\n'
                  '+------------------+\n'
                  '|     /\\_/\\       |\n'
                  '|    ( o.o )      |\n'
                  '+------------------+\n'
                  '\nConclusión del artículo.\n')
        parts = segment(source)
        literal = ''.join(part.text for part in parts if not part.translate)
        self.assertIn('mov ax, 1234h ; comentario original\n', literal)
        self.assertIn('int 21h\n', literal)
        self.assertIn('|    ( o.o )      |\n', literal)
        self.assertEqual([p.text for p in parts if p.translate],
                         ['Explicación del ejemplo.', 'Conclusión del artículo.'])

    def test_no_sentence_disappears_at_chunk_boundaries(self):
        text = 'Primera oración. ' + 'palabra ' * 200 + 'Última oración.'
        parts = split_prose(text)
        self.assertEqual(''.join(p.text for p in parts), text)
        self.assertTrue(all(len(p.text) <= 500 for p in parts if p.translate))

    def test_numeric_identifiers_and_addresses_round_trip(self):
        source = r'Versión 4.0: prueba.exe, C:\DOS, 1998 y http://example.com/a. Escribe a a@example.com.'
        masked, protected = mask(source)
        self.assertEqual(unmask(masked, protected), source)
        with self.assertRaises(ValueError):
            unmask('Sin los identificadores', protected)
        with self.assertRaises(ValueError):
            unmask(masked + ' ZXQXZ', protected)

    def test_numbered_lists_do_not_merge_into_sentences(self):
        parts = segment('1. El cuerpo será abierto por los actores\n'
                        '2. Se mostrarán órganos no humanos\n')
        prose = [p.text for p in parts if p.translate]
        self.assertEqual(prose, ['El cuerpo será abierto por los actores',
                                'Se mostrarán órganos no humanos'])
        self.assertEqual(''.join(p.text for p in parts),
                         '1. El cuerpo será abierto por los actores\n'
                         '2. Se mostrarán órganos no humanos\n')

    def test_historical_names_are_not_translated(self):
        source = 'El Radiaktivo Newz por BadBit, hecho en Visual Basic.'
        masked, protected = mask(source)
        self.assertEqual(protected, ['El Radiaktivo Newz', 'BadBit', 'Visual Basic'])
        self.assertEqual(unmask(masked, protected), source)

    def test_mirc_aliases_remain_executable(self):
        source = '/chiste1 /say \x034¿Porqué los focos están gorditos? Porque van a dar a luz.\n'
        parts = segment(source)
        self.assertFalse(any(part.translate for part in parts))
        self.assertEqual(''.join(part.text for part in parts), source)

    def test_english_passages_require_substantial_language_evidence(self):
        class Classifier:
            def classify(self, text):
                return 'en', 0.999
        classifier = Classifier()
        self.assertTrue(is_english('The government should know that we only want knowledge.', classifier))
        self.assertFalse(is_english('El gobierno debería saber que solo queremos conocimiento.', classifier))
        self.assertFalse(is_english('Windows and Microsoft', classifier))

    def test_changed_versions_and_missing_addresses_are_rejected(self):
        source = 'Windows 98: archivo.exe; contacto a@example.com.'
        self.assertTrue(literals_preserved(source, 'Windows 98: archivo.exe; contact a@example.com.'))
        self.assertFalse(literals_preserved(source, 'Windows 95: archivo.exe; contact a@example.com.'))
        self.assertFalse(literals_preserved(source, 'Windows 98: archivo.exe; contact the author.'))

    def test_basic_file_operations_are_not_translated(self):
        source = 'Open "infectado.doc" For Input As #1\nClose #1\nSetAttr "c:\\ethan.___", 6\n'
        parts = segment(source)
        self.assertFalse(any(p.translate for p in parts))
        self.assertEqual(''.join(p.text for p in parts), source)

    def test_phonetic_definitions_are_prose_not_programs(self):
        parts = segment('a = como en casa\n')
        self.assertEqual([p.text for p in parts if p.translate], ['como en casa'])
        self.assertEqual(''.join(p.text for p in parts), 'a = como en casa\n')


if __name__ == '__main__':
    unittest.main()
