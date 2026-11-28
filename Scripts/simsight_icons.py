"""Pictures for the rows of the mod's windows.

A row the game gets with no picture shows a red X (seen 2026-11-28 in
Create and edit Sims). Every row now gets one: a themed icon when the row
says what it is about, else the active Sim's portrait.

Icons come from the game's own tuning, looked up at runtime so they follow
EA's patches: interaction icons by tuning name (the Rename icon, Ask to Move
In...), and the Sim's own trait, aspiration and career icons. All checked in
game with the dev console on 2026-11-28 (game 1.129).

A row's icon can be:
- a sims4.resources.Key (an icon from tuning),
- a game object or Sim (its thumbnail),
- a name from INTERACTION_ICONS ('rename', 'move_in', ...),
- None: the active Sim's portrait.
"""

from __future__ import annotations

from typing import Any

import simsight_log


# Kind -> the interaction tuning whose pie-menu icon fits it.
INTERACTION_ICONS = {
    'rename': 'rename_Generic',
    'tools': 'object_Repair_AlarmClock',  # a wrench
    'social': 'mixer_social_DismissEvilWays_targeted_Friendly_alwaysOn',  # thumbs up
    'travel': 'relationship_panel_mapPicker_AskOnDate_Teen',  # a car
    'camera': 'photography_TakePhoto_CellPhone_MusicFestival',
    'move_in': 'mixer_social_AskMoveIn_targeted_Friendly_alwaysOn',
    'family': 'hottub_tryForBaby_Female_Picker',
    'style': 'solo_StyleInfluencer_CreateTrend_Female',
}

_resolved: dict[str, Any] = {}


def _interaction_icon(kind: str) -> Any:
    """The pie-menu icon of the interaction tuning for kind, or None."""
    if kind in _resolved:
        return _resolved[kind]
    name = INTERACTION_ICONS.get(kind)
    key = None
    if name:
        try:
            import services
            from sims4.resources import Types

            manager = services.get_instance_manager(Types.INTERACTION)
            tuning = next((t for t in manager.types.values() if t.__name__ == name), None)
            factory = getattr(tuning, 'pie_menu_icon', None)
            if factory is not None:
                key = getattr(factory(None), 'icon_resource', None)
        except Exception:
            simsight_log.error(f'icons: {kind}')
    _resolved[kind] = key
    return key


def trait_icon(sim_info: Any) -> Any:
    traits = list(getattr(sim_info.trait_tracker, 'personality_traits', ()) or ())
    return getattr(traits[0], 'icon', None) if traits else None


def aspiration_icon(sim_info: Any) -> Any:
    return getattr(sim_info.primary_aspiration, 'icon', None)


def career_icon(sim_info: Any) -> Any:
    careers = list(sim_info.career_tracker.careers.values())
    if not careers:
        return None
    return getattr(careers[0].current_track_tuning, 'icon', None)


def _is_key(value: Any) -> bool:
    # sims4.resources.Key is native (_resourceman.Key), absent from the stubs:
    # a resource key has type, group and instance, and no object id.
    return all(hasattr(value, n) for n in ('type', 'group', 'instance')) and not hasattr(
        value, 'id'
    )


def row_icon(icon: Any) -> tuple[Any, Any]:
    """(icon key, icon info) for an ObjectPickerRow: never both None, so the
    game never draws its red X."""
    from distributor.shared_messages import IconInfoData

    if isinstance(icon, str):
        icon = _interaction_icon(icon)
    if icon is not None and _is_key(icon):
        return icon, IconInfoData(icon_resource=icon)
    if icon is None:
        import services

        icon = services.get_active_sim()
    if icon is None:
        return None, None
    return None, IconInfoData(obj_instance=icon)


def skill_icon(sim_info: Any) -> Any:
    """The icon of the Sim's highest skill, or None."""
    skills = sorted(sim_info.all_skills(), key=lambda s: -s.get_user_value())
    return getattr(skills[0], 'icon', None) if skills else None


# Accessibility menu entries (their terms) -> icon: a kind above, or a
# function of the active Sim's info. Entries not listed show the Sim's
# portrait. Chosen by looking at them in game (2026-11-28); the game has no
# icon for needs or mood.
HUB_ICONS: dict[str, Any] = {
    'companion setup': 'tools',
    'Sims': 'social',
    'places': 'travel',
    'home and lot': 'move_in',
    'skills': skill_icon,
    'wishes and aspirations': aspiration_icon,
    'relationships': 'family',
    'career': career_icon,
    'photography controls': 'camera',
}


def hub_icon(term: str) -> Any:
    """The icon for an accessibility menu entry (None: the Sim's portrait)."""
    icon = HUB_ICONS.get(term)
    if callable(icon):
        import services

        sim = services.get_active_sim()
        try:
            return icon(sim.sim_info) if sim is not None else None
        except Exception:
            simsight_log.error(f'icons: {term}')
            return None
    return icon
