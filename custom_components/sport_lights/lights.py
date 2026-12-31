"""Drive the bulbs: flash, amber light, ambience, and back as before."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.state import async_reproduce_state
from homeassistant.helpers.storage import Store

from .const import (
    CONF_LIGHTS,
    CONF_OPPONENT_LIGHTS,
    DOMAIN,
    FADES,
    FIXED,
    FLASH_SECONDS,
    ROLE_AUTO,
    ROLE_NONE,
    ROLE_WHITE,
)
from .effects import AMBER_RGB, Effect, Look, amber, dim, fade, to_rgb

_LOGGER = logging.getLogger(__name__)

CALL_TIMEOUT = 15
SCENE = "Scene"
DEFAULT_BRIGHTNESS = 50
SETTLE = 0.5  # a dimmer being dragged


@dataclass
class Saved:
    """How bulbs were, and the scene recipes they held."""

    states: dict[str, State] = field(default_factory=dict)
    codes: dict[str, str] = field(default_factory=dict)  # light -> text entity
    before: dict[str, str] = field(default_factory=dict)  # light -> recipe


def _level(state: State) -> int:
    """Return a bulb's brightness on Tuya's 0-1000 scale."""
    return round((state.attributes.get("brightness") or 128) / 255 * 1000)


class Lights:
    """The chosen bulbs. One thing plays at a time, under the lock."""

    def __init__(self, hass: HomeAssistant, config: dict) -> None:
        self.hass = hass
        self.config = config
        self.lock = asyncio.Lock()
        self.ambient: Saved | None = None
        self.roles: dict[str, str] = {}
        self.flash_intensity = 100
        self._levels: dict[str, int] = {}  # lamps dimmed on their own, in percent
        self._dimmed: CALLBACK_TYPE | None = None
        self._painted: dict[str, tuple] = {}
        self._goal = asyncio.Event()
        self._store: Store[dict] = Store(hass, 1, f"{DOMAIN}.ambience")

    async def load(self) -> None:
        """Recall how the bulbs were if we stopped during the ambience."""
        if data := await self._store.async_load():
            states = [State.from_dict(item) for item in data["states"]]
            self.ambient = Saved(
                {state.entity_id: state for state in states if state},
                data["codes"],
                data["before"],
            )

    # Finding bulbs

    def _bulbs(self) -> list[str]:
        """Return every chosen bulb."""
        return self._expand(
            [
                *self.config.get(CONF_LIGHTS, []),
                *(self.config.get(CONF_OPPONENT_LIGHTS) or []),
            ]
        )

    def _expand(self, lights: list[str]) -> list[str]:
        """Replace groups by their members."""
        bulbs: list[str] = []
        pending = list(lights)
        seen: set[str] = set()
        while pending:
            entity_id = pending.pop(0)
            if entity_id in seen:
                continue
            seen.add(entity_id)
            state = self.hass.states.get(entity_id)
            members = state.attributes.get(ATTR_ENTITY_ID) if state else None
            if isinstance(members, (list, tuple)):
                pending.extend(members)
            else:
                bulbs.append(entity_id)
        return bulbs

    def _scene_code_entity(self, light: str) -> er.RegistryEntry | None:
        """Return the Tuya Local text entity holding a bulb's scene code."""
        registry = er.async_get(self.hass)
        entry = registry.async_get(light)
        if entry is None or entry.platform != "tuya_local" or not entry.device_id:
            return None
        for other in er.async_entries_for_device(
            registry, entry.device_id, include_disabled_entities=True
        ):
            if other.domain == "text" and (
                other.translation_key == "scene" or "scene" in other.entity_id
            ):
                return other
        return None

    @callback
    def enable_scene_codes(self) -> None:
        """Turn on the scene code entity Tuya Local leaves disabled."""
        registry = er.async_get(self.hass)
        for light in self._bulbs():
            entry = self._scene_code_entity(light)
            if entry and entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
                registry.async_update_entity(entry.entity_id, disabled_by=None)

    async def call(self, domain: str, service: str, data: dict) -> None:
        """Call an action; one failing bulb must not stop the others."""
        try:
            async with asyncio.timeout(CALL_TIMEOUT):
                await self.hass.services.async_call(
                    domain, service, data, blocking=True
                )
        except Exception as err:  # noqa: BLE001 - any bulb integration may raise anything
            _LOGGER.warning("%s.%s failed: %r", domain, service, err)

    # Goal and penalty

    async def flash(self, team: str, effect: Effect) -> str:
        """Play a goal effect, put the lights back, and say what was used."""
        self._goal.set()  # a goal does not wait for a penalty light
        async with self.lock:
            saved = self._capture(self._bulbs())
            if not saved.states:
                return "Aucune lumière disponible."
            scenes = list(saved.codes)
            colors = [light for light in saved.states if light not in scenes]
            try:
                await self._play(effect, saved.codes, colors)
            finally:
                await self._put_back(saved, scenes)
        message = f"{team} : {len(saved.states)} ampoule(s)."
        if any(self.can_fade(light) for light in colors):
            message += " Tuya Local se prépare encore, réessaie dans une minute."
        return message

    async def alert(self, seconds: float) -> str:
        """Hold every bulb amber for a while, unless a goal comes up."""
        async with self.lock:
            self._goal.clear()
            saved = self._capture(self._bulbs())
            if not saved.states:
                return "Aucune lumière disponible."
            calls = []
            for light, state in saved.states.items():
                if light in saved.codes:
                    code = amber(self._amber_level(light, state))
                    calls.append(self._play_scene(light, saved.codes[light], code))
                    continue
                data = {ATTR_ENTITY_ID: light, "rgb_color": list(AMBER_RGB)}
                if state.state != STATE_ON:
                    data["brightness_pct"] = DEFAULT_BRIGHTNESS
                calls.append(self.call("light", "turn_on", data))
            try:
                await asyncio.gather(*calls)
                async with asyncio.timeout(seconds):
                    await self._goal.wait()
            except TimeoutError:
                pass
            finally:
                await self._put_back(saved, list(saved.codes))
        return f"{len(saved.states)} ampoule(s)."

    async def _put_back(self, saved: Saved, scenes: list[str]) -> None:
        # Shielded so a reload in the middle never leaves bulbs playing.
        await asyncio.shield(self.hass.async_create_task(self._restore(saved, scenes)))

    async def _play(
        self, effect: Effect, scenes: dict[str, str], colors: list[str]
    ) -> None:
        end = time.monotonic() + FLASH_SECONDS
        # Side by side, so that one brand never waits for the other.
        await asyncio.gather(
            self._play_scenes(effect, scenes), self._strobe(effect, colors, end)
        )
        await asyncio.sleep(max(0, end - time.monotonic()))

    async def _play_scenes(self, effect: Effect, scenes: dict[str, str]) -> None:
        if scenes:
            code = dim(effect.code, self.flash_intensity)
            texts = {ATTR_ENTITY_ID: list(scenes.values()), "value": code}
            await self.call("text", "set_value", texts)
            lights = {ATTR_ENTITY_ID: list(scenes), "effect": SCENE}
            await self.call("light", "turn_on", lights)

    async def _strobe(self, effect: Effect, colors: list[str], end: float) -> None:
        if not colors:
            return
        steps = [
            step
            for color in effect.colors
            for step in ([color, (0, 0, 0)] if effect.blackout else [color])
        ]
        level = {"brightness_pct": self.flash_intensity}
        first = {"rgb_color": list(effect.colors[0]), **level}
        await self.call("light", "turn_on", {ATTR_ENTITY_ID: colors, **first})
        while time.monotonic() < end:
            for step in steps:
                data = {ATTR_ENTITY_ID: colors, "rgb_color": list(step)}
                if any(step) and self.flash_intensity < 100:
                    data |= level
                # Command and wait start together to keep an even rhythm.
                await asyncio.gather(
                    self.call("light", "turn_on", data), asyncio.sleep(effect.step)
                )

    def _capture(self, lights: list[str]) -> Saved:
        """Note how the available lights are."""
        saved = Saved()
        for light in lights:
            state = self.hass.states.get(light)
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                continue
            saved.states[light] = state
            if SCENE not in (state.attributes.get("effect_list") or []):
                continue
            entry = self._scene_code_entity(light)
            text = self.hass.states.get(entry.entity_id) if entry else None
            if text and text.state != STATE_UNAVAILABLE:
                saved.codes[light] = entry.entity_id
                saved.before[light] = text.state
        return saved

    async def _restore(self, saved: Saved, scenes: list[str]) -> None:
        """Put lights back; scenes are those that may be playing one now."""
        unknown = (None, "", STATE_UNKNOWN, STATE_UNAVAILABLE)
        replay = {
            light: saved.before.get(light)
            for light, state in saved.states.items()
            if state.state == STATE_ON and state.attributes.get("effect") == SCENE
        }
        # Leaving a scene through off forces the old state to be sent.
        leaving = [light for light in scenes if light not in replay]
        steady = [
            state
            for light, state in saved.states.items()
            if light not in replay and light not in leaving
        ]
        await asyncio.gather(
            self._reproduce(steady),
            self._leave_scenes(leaving, saved),
            *(
                # It was playing a scene of its own: give that recipe back.
                self._play_scene(light, saved.codes[light], recipe)
                for light, recipe in replay.items()
                if recipe not in unknown
            ),
        )

    async def _leave_scenes(self, lights: list[str], saved: Saved) -> None:
        if lights:
            await self.call("light", "turn_off", {ATTR_ENTITY_ID: lights})
            await asyncio.sleep(1)
            await self._reproduce([saved.states[light] for light in lights])

    async def _reproduce(self, states: list[State]) -> None:
        try:
            async with asyncio.timeout(CALL_TIMEOUT):
                await async_reproduce_state(self.hass, states)
        except Exception as err:  # noqa: BLE001 - as in call
            _LOGGER.warning("Lights not fully restored: %r", err)

    # Ambience

    def bulbs(self) -> list[str]:
        """Return the lamps that can be given a colour."""
        return self._bulbs()

    def roles_for(self, light: str) -> list[str]:
        """Return what a lamp can be asked to show."""
        fades = list(FADES) if self.can_fade(light) else []
        mine, theirs = list(FIXED)[:3], list(FIXED)[3:]
        return [
            ROLE_AUTO,
            *fades[:1],
            *mine,
            *fades[1:],
            *theirs,
            ROLE_WHITE,
            ROLE_NONE,
        ]

    def role(self, light: str) -> str:
        """Return what a lamp was asked to show."""
        if light in self.roles:
            return self.roles[light]
        # Lamps set aside for the opponent in the form, before version 2.1.
        if light in self._expand(self.config.get(CONF_OPPONENT_LIGHTS) or []):
            fade_role, fixed = list(FADES)[1], list(FIXED)[3]
            return fade_role if self.can_fade(light) else fixed
        return ROLE_AUTO

    # Dimming

    @callback
    def follow_dimmers(self, repaint: Callable[[], None]) -> CALLBACK_TYPE:
        """Dim a fading bulb when its own dimmer moves.

        The bulb takes note of the new brightness, but the scene it plays holds
        its own: it has to be sent again.
        """

        @callback
        def changed(event: Event[EventStateChangedData]) -> None:
            light = event.data["entity_id"]
            old, new = event.data["old_state"], event.data["new_state"]
            if (
                self.lock.locked()
                or self._painted.get(light, ("",))[0] != "fade"
                or old is None
                or new is None
                or new.state != STATE_ON
            ):
                return
            level = new.attributes.get("brightness")
            before = old.attributes.get("brightness")
            if not level or not before or level == before:
                return
            if old.attributes.get("hs_color") != new.attributes.get("hs_color"):
                return  # another colour was picked by hand: leave the lamp alone
            self._levels[light] = max(1, round(level / 255 * 100))
            if self._dimmed:
                self._dimmed()

            @callback
            def settle(_now) -> None:
                self._dimmed = None
                repaint()

            self._dimmed = async_call_later(self.hass, SETTLE, settle)

        stop = async_track_state_change_event(self.hass, self._bulbs(), changed)

        @callback
        def done() -> None:
            stop()
            if self._dimmed:
                self._dimmed()

        return done

    @callback
    def dim_all(self) -> None:
        """Let the common intensity win over lamps dimmed on their own."""
        self._levels.clear()

    def _amber_level(self, light: str, state: State) -> int:
        """Return how bright a lamp is now, on Tuya's scale."""
        if light in self._painted:
            return self._painted[light][-1] * 10
        return _level(state)

    def _targets(
        self, sides: list[Look], both: bool, speed: int, intensity: int
    ) -> dict:
        """Say what each lamp shows: a palette to fade, one colour, or None.

        sides holds the looks of one's own team and of the opponent. The last
        item is the brightness, in percent.
        """
        bulbs = self._bulbs()
        fading = {light for light in bulbs if self.can_fade(light)}
        result: dict[str, tuple | None] = {}
        ranks: dict[tuple[bool, int], int] = {}
        place = 0
        # Once a lamp is set aside for the opponent, the others are one's own.
        theirs = {role for role, side in FADES.items() if side}
        theirs |= {role for role, (side, _) in FIXED.items() if side}
        if any(self.role(light) in theirs for light in bulbs):
            both = False
        # Bulbs that fade first, so both teams show with one of each kind.
        for light in sorted(bulbs, key=lambda b: b not in fading):
            role = self.role(light)
            level = self._levels.get(light, intensity)
            if role == ROLE_NONE:
                result[light] = None
                continue
            if role == ROLE_WHITE:
                result[light] = ("fixed", (255, 255, 255), level)
                continue
            if role in FIXED:
                side, rank = FIXED[role]
                fades = False
            elif role in FADES:
                side, rank, fades = FADES[role], 0, light in fading
            else:
                side, fades = place % 2 if both else 0, light in fading
                place += 1
                rank = ranks.get((fades, side), 0)
                ranks[fades, side] = rank + 1
            side_look = sides[side]
            if fades and len(side_look.palette) > 1:
                result[light] = ("fade", side_look.palette, speed, level)
            else:
                shades = side_look.shades
                if role == ROLE_AUTO:
                    shades = shades[:2]  # the two main ones
                color = to_rgb(shades[rank % len(shades)])
                result[light] = ("fixed", color, level)
        return result

    async def paint(
        self, sides: list[Look], both: bool, speed: int, intensity: int
    ) -> bool:
        """Colour the bulbs once each, so a change made by hand is kept.

        Returns whether any bulb shows the ambience.
        """
        async with self.lock:
            targets = self._targets(sides, both, speed, intensity)
            await self._release([b for b, target in targets.items() if target is None])
            await self._paint(targets)
        return bool(self._painted)

    async def _release(self, lights: list[str]) -> None:
        """Give back bulbs that no longer take part."""
        held = self.ambient.states if self.ambient else {}
        saved = Saved()
        for light in lights:
            if light in held and self._painted.pop(light, None):
                saved.states[light] = held.pop(light)
                if light in self.ambient.codes:
                    saved.codes[light] = self.ambient.codes.pop(light)
                    saved.before[light] = self.ambient.before.pop(light)
        if saved.states:
            await self._remember()
            await self._restore(saved, self._playing(saved.states))

    def _playing(self, lights) -> list[str]:
        """Return the bulbs playing a scene right now."""
        states = {light: self.hass.states.get(light) for light in lights}
        return [
            b for b, s in states.items() if s and s.attributes.get("effect") == SCENE
        ]

    async def _remember(self) -> None:
        """Keep on disk how the bulbs were, in case the power goes out."""
        await self._store.async_save(
            {
                "states": [s.as_dict() for s in self.ambient.states.values()],
                "codes": self.ambient.codes,
                "before": self.ambient.before,
            }
        )

    async def _paint(self, targets: dict[str, tuple | None]) -> None:
        now = self._capture(
            [
                light
                for light, target in targets.items()
                if target and self._painted.get(light) != target
            ]
        )
        if not now.states:
            return
        if self.ambient is None:
            self.ambient = Saved()
        fresh = [light for light in now.states if light not in self.ambient.states]
        for light in fresh:
            self.ambient.states[light] = now.states[light]
            if light in now.codes:
                self.ambient.codes[light] = now.codes[light]
                self.ambient.before[light] = now.before[light]
        if fresh:
            await self._remember()
        fixed = {}
        calls = []
        for light, state in now.states.items():
            shown = self._painted.get(light)
            self._painted[light] = targets[light]
            kind, value, *speed, level = targets[light]
            if kind == "fade" and light in now.codes:
                code = fade(value, speed[0], level * 10)
                calls.append(self._play_scene(light, now.codes[light], code))
                continue
            if kind == "fade":  # its scene entity is not ready
                value = to_rgb(value[0])
            data = {ATTR_ENTITY_ID: light, "rgb_color": list(value)}
            if state.state != STATE_ON or shown is None or shown[-1] != level:
                data["brightness_pct"] = level  # else keep one set by hand
            fixed[light] = data
        await asyncio.gather(*calls, self._hold(fixed))

    async def _hold(self, wanted: dict[str, dict]) -> None:
        """Give bulbs one colour each."""
        if leaving := self._playing(wanted):
            # Tuya Local only leaves a scene for a colour by way of off.
            await self.call("light", "turn_off", {ATTR_ENTITY_ID: leaving})
            await asyncio.sleep(1)
        for light in leaving:
            wanted[light]["brightness_pct"] = self._painted[light][-1]
        await asyncio.gather(
            *(self.call("light", "turn_on", data) for data in wanted.values())
        )

    def can_fade(self, light: str) -> bool:
        """Return whether a lamp has a scene engine of its own."""
        state = self.hass.states.get(light)
        if state and SCENE in (state.attributes.get("effect_list") or []):
            return True
        return self._scene_code_entity(light) is not None

    async def _play_scene(self, light: str, text: str, code: str) -> None:
        await self.call("text", "set_value", {ATTR_ENTITY_ID: text, "value": code})
        await self.call("light", "turn_on", {ATTR_ENTITY_ID: light, "effect": SCENE})

    async def end(self) -> None:
        """Put the bulbs back as they were before the ambience."""
        async with self.lock:
            self._painted.clear()
            self._levels.clear()
            if self.ambient is None:
                return
            playing = self._playing(self.ambient.states)
            for light in list(self.ambient.states):
                state = self.hass.states.get(light)
                if state and state.state == STATE_OFF:
                    del self.ambient.states[light]  # turned off by hand: stays off
                    playing = [other for other in playing if other != light]
            if self.ambient.states:
                await self._restore(self.ambient, playing)
            self.ambient = None
            await self._store.async_remove()
