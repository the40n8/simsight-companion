"""Dev console: off without the dev-console file; Python snippets print
like the interactive prompt; console output is captured and restored."""

import os
import tempfile
import unittest

import fakegame

fakegame.scripts_on_path()

shown = []


def native_output(s, context=None):
    shown.append(s)


class Client:
    id = 7


class ClientManager:
    def get_first_client(self):
        return Client()


def execute(line, connection):
    commands.cheat_output('ran {} on {}'.format(line, connection), connection)


commands = fakegame.module(
    'sims4.commands',
    output=native_output,
    cheat_output=native_output,
    automation_output=native_output,
    execute=execute,
)
sims4 = fakegame.module('sims4', commands=commands)
fakegame.module('services', client_manager=ClientManager)

from simsight_bridge import dev  # noqa: E402


class DevConsole(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix='simsight-dev-')
        dev._data_dir = lambda: self.home
        del shown[:]

    def turn_on(self):
        with open(os.path.join(self.home, dev.DEV_FILE), 'w') as f:
            f.write('token')

    def test_off_without_the_file(self):
        self.assertEqual(dev.handle({'python': '1'}), (False, 'dev_off'))

    def test_python_prints_the_last_expression(self):
        self.turn_on()
        ok, _, extra = dev.handle({'python': 'x = 20\nprint("hi")\nx + 1'})
        self.assertTrue(ok)
        self.assertEqual(extra['output'], 'hi\n21\n')
        # Names stay between snippets.
        self.assertEqual(dev.handle({'python': 'x'})[2]['output'], '20\n')

    def test_python_errors_come_back_as_text(self):
        self.turn_on()
        ok, _, extra = dev.handle({'python': '1/0'})
        self.assertTrue(ok)
        self.assertIn('ZeroDivisionError', extra['output'])
        ok, _, extra = dev.handle({'python': 'raise SystemExit'})
        self.assertIn('SystemExit', extra['output'])

    def test_console_output_is_captured_and_still_shown(self):
        self.turn_on()
        ok, _, extra = dev.handle({'console': 'simsight.objdiag puddle'})
        self.assertTrue(ok)
        self.assertEqual(extra['output'], 'ran simsight.objdiag puddle on 7')
        self.assertEqual(shown, ['ran simsight.objdiag puddle on 7'])
        self.assertIs(commands.cheat_output, native_output)  # restored


if __name__ == '__main__':
    unittest.main()
