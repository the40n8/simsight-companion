"""EA's placeholder text (puddles named "DEBUG") never reaches the player."""

import unittest

import fakegame

fakegame.scripts_on_path()

from simsight_placeholder import clean, clean_or, is_placeholder  # noqa: E402


class Placeholder(unittest.TestCase):
    def test_whole_placeholders(self):
        for text in (
            'DEBUG',
            'debug',
            ' Debug. ',
            '',
            '   ',
            'TODO',
            '***LOC 0x1A2B3C4D***',
            '0x1A2B3C4D',
        ):
            self.assertTrue(is_placeholder(text), text)
            self.assertEqual(clean(text), '', text)

    def test_real_text_is_untouched(self):
        for text in (
            'Puddle',
            'Mop. 2 options',
            'Energy low.',
            'Bob: Energy low.',
            'Debugging Skill',
            'Career: None',
            'Temp agency',
        ):
            self.assertEqual(clean(text), text)

    def test_placeholder_parts_are_dropped(self):
        self.assertEqual(clean('DEBUG. Mop'), 'Mop')
        self.assertEqual(clean('Mop. DEBUG'), 'Mop')
        self.assertEqual(clean('Name: DEBUG, 3 options'), 'Name, 3 options')
        self.assertEqual(clean('Clean up DEBUG'), 'Clean up')
        self.assertEqual(clean('Debug Fill Needs'), 'Fill Needs')

    def test_the_word_never_survives(self):
        for text in (
            'DEBUG',
            'DEBUG. Mop',
            'Mop DEBUG puddle',
            'x - debug - y',
            'Placeholder text',
        ):
            self.assertNotIn('debug', clean(text).lower(), text)
            self.assertNotIn('placeholder', clean(text).lower(), text)

    def test_fallback(self):
        self.assertEqual(clean_or('DEBUG', 'Puddle'), 'Puddle')
        self.assertEqual(clean_or('Mop', 'Puddle'), 'Mop')
        self.assertEqual(clean_or('DEBUG', 'DEBUG'), '')


if __name__ == '__main__':
    unittest.main()
