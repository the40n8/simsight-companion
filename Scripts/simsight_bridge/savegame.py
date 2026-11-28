"""Saving the game from the setup page, before an update (saveAndQuit).

UNTESTED IN THE REAL GAME. Written from EA's own code
(server_commands/persistence_commands.override_save_slot, the save the
game's menu asks for, and services/persistence_service), and checked only
offline with stand-ins (mac/tests/test_bridge_commands.py). Try it in a
game session before relying on it.

The save runs on EA's save timeline over the next game ticks, so the
answer comes in steps: 'saving' while it runs, then ok or why not. The
bridge asks again while the answer is 'saving'.

It never quits the game: EA's Python has no call that quits safely (the
game's client does that), so the player quits once it says saved. To keep
saves safe it only saves into the slot the game was loaded from, never
while EA's save lock is held or another save runs (starting a save ends a
running one), and it says so when the save did not succeed.
"""

from __future__ import annotations


import time
from typing import TYPE_CHECKING, Any

import simsight_log
import simsight_speech as speech

from .state import log


if TYPE_CHECKING:
    from collections.abc import Generator

    from .state import Answer, Json

# A save that has not finished after this long is reported as failed.
_LIMIT = 180.0
# A finished save is reported to the next ask within this time; later, an
# ask starts a new save.
_FRESH = 60.0


class _Job:
    def __init__(self, started: float) -> None:
        self.started = started
        self.finished = 0.0
        self.result: str | None = None  # 'ok' or a reason, once finished


class _Saves:
    def __init__(self) -> None:
        self.job: _Job | None = None  # the save asked for last


_saves = _Saves()


def save_and_quit(_c: Json) -> Answer:
    """The saveAndQuit command: start a save, or say how it went."""
    now = time.monotonic()
    job = _saves.job
    if job is not None:
        if job.result is None:
            if now - job.started < _LIMIT:
                return False, 'saving'
            _saves.job = None
            log('save: not finished in time')
            return False, 'save_failed'
        _saves.job = None
        if now - job.finished < _FRESH:
            return (True, '') if job.result == 'ok' else (False, job.result)
    return _start(now)


def _start(now: float) -> Answer:
    import services
    from services.persistence_service import AUTO_SAVE_SLOT_ID, SaveGameData, SaveGameResult

    service = services.get_persistence_service()
    if service is None:
        return False, 'save_failed'
    # A save already running (the player's, or an autosave): EA's save_using
    # would end it to start ours.
    if service.is_save_locked() or service.save_timeline is not None:
        return False, 'save_locked'
    slot = service.get_save_slot_proto_buff()
    slot_id = int(getattr(slot, 'slot_id', 0) or 0)
    # 0 and 1 are not a player's slot (EA counts manual saves above 1).
    if slot_id <= 1 or slot_id == AUTO_SAVE_SLOT_ID:
        return False, 'never_saved'
    # As override_save_slot: this slot, its own name, replacing it.
    data = SaveGameData(slot_id, str(getattr(slot, 'slot_name', '') or ''), True, None)
    job = _Job(now)

    def save_gen(timeline: Any) -> Generator[Any, Any, Any]:
        result = None
        try:
            result = yield from service.save_game_gen(
                timeline, data, send_save_message=True, check_cooldown=False
            )
        except Exception:
            simsight_log.error('bridge: save for the setup page')
        finally:
            # Also when the timeline ends the save (GeneratorExit): not saved.
            _finished(job, result, SaveGameResult)
        return result

    service.save_using(save_gen)
    _saves.job = job
    log(f'save: started in slot {slot_id}')
    return False, 'saving'


def _finished(job: _Job, result: Any, results: Any) -> None:
    if result == results.SUCCESS:
        job.result = 'ok'
        speech.speak('Saved. You can quit the game now.', source='event', explicit=True)
    else:
        job.result = 'save_locked' if result == results.FAILED_SAVE_LOCKED else 'save_failed'
        speech.speak(
            'The game was not saved. Do not quit yet: save from the game menu.',
            source='event',
            explicit=True,
        )
    job.finished = time.monotonic()
    log(f'save: {job.result} ({result!r})')
