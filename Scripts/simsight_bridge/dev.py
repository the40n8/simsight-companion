"""Development console: console commands and Python sent by a developer
through the bridge (POST /dev/run on this Mac), run on the game's tick,
answered with what they printed.

Off unless the bridge's data folder holds the dev-console file (the same
file the bridge checks, with the token callers must send). Checked on every
command, so deleting the file turns it off at once. Players never have it.

Console output: EA's Output/CheatOutput/AutomationOutput look up
sims4.commands.output / cheat_output / automation_output when called, so
replacing those three for the duration of one command captures what it
prints (and still shows it in the game's console).
"""

from __future__ import annotations

import ast
import contextlib
import io
import os
import sys
import traceback
from typing import TYPE_CHECKING, Any

import simsight_log


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from .state import Answer, Json


DEV_FILE = 'dev-console'
MAX_OUTPUT = 512 * 1024  # characters sent back (one pipe line is at most 4 MB)

# Names kept between Python snippets, like an interactive session.
_namespace: dict[str, Any] = {}


def _data_dir() -> str:
    """The bridge's data folder (osutil.DataDir in the bridge)."""
    if sys.platform == 'win32':
        base = os.environ.get('APPDATA', os.path.expanduser('~'))
    else:
        base = os.path.expanduser('~/Library/Application Support')
    return os.path.join(base, 'SimSightCompanion')


def enabled() -> bool:
    return os.path.isfile(os.path.join(_data_dir(), DEV_FILE))


@contextlib.contextmanager
def _captured_console(lines: list[str]) -> Iterator[None]:
    from sims4 import commands

    names = ('output', 'cheat_output', 'automation_output')
    originals: dict[str, Callable[..., Any]] = {name: getattr(commands, name) for name in names}

    def capture(original: Callable[..., Any]) -> Callable[..., Any]:
        def dev_output(s: Any, context: Any = None) -> Any:
            lines.append(str(s))
            return original(s, context)

        return dev_output

    for name, original in originals.items():
        setattr(commands, name, capture(original))
    try:
        yield
    finally:
        for name, original in originals.items():
            setattr(commands, name, original)


def run_console(line: str) -> str:
    import services
    from sims4 import commands

    client = services.client_manager().get_first_client()
    connection = client.id if client is not None else 0
    lines: list[str] = []
    with _captured_console(lines):
        commands.execute(line, connection)
    return '\n'.join(lines)


def _namespace_for_python() -> dict[str, Any]:
    if not _namespace:
        import services
        import sims4

        _namespace.update({'__name__': 'simsight_dev', 'services': services, 'sims4': sims4})
    return _namespace


def run_python(source: str) -> str:
    """Run statements; a final expression's value is printed, like the
    interactive prompt. Errors come back as a traceback, not raised."""
    out = io.StringIO()
    namespace = _namespace_for_python()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            tree = ast.parse(source, '<dev>', 'exec')
            last = tree.body[-1] if tree.body else None
            if isinstance(last, ast.Expr):
                tree.body.pop()
                exec(compile(tree, '<dev>', 'exec'), namespace)
                value = eval(compile(ast.Expression(last.value), '<dev>', 'eval'), namespace)
                if value is not None:
                    print(repr(value))
            else:
                exec(compile(tree, '<dev>', 'exec'), namespace)
        except BaseException:  # a snippet's error (even SystemExit) must never reach the game
            traceback.print_exc()
            simsight_log.error('dev console: python snippet')
    return out.getvalue()


def handle(c: Json) -> Answer:
    if not enabled():
        return False, 'dev_off'
    console = c.get('console', '')
    python = c.get('python', '')
    try:
        output = run_console(console) if console else run_python(python)
    except Exception:
        simsight_log.error('dev console')
        output = traceback.format_exc()
    simsight_log.line(f'dev: ran {"console" if console else "python"} ({len(output)} chars out)')
    return True, '', {'output': output[:MAX_OUTPUT]}
