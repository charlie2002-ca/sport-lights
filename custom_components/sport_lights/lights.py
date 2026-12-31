"""Drive the bulbs: flash, amber light, ambience, and back as before."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.state import async_reproduce_state
from homeassistant.helpers.storage import Store

from .const import CONF_LIGHTS, CONF_OPPONENT_LIGHTS, DOMAIN, FLASH_SECONDS
from .effects import AMBER_RGB, Effect, amber, dominants, fade

_LOGGER = logging.getLogger(__name__)

CALL_TIMEOUT = 15
SCENE = "Scene"
DEFAULT_BRIGHTNESS = 50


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
        self._painted: set[str] = set()
        self._scheme: tuple | None = None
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
        if any(self._can_fade(light) for light in colors):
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
                    code = amber(_level(state))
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
            texts = {ATTR_ENTITY_ID: list(scenes.values()), "value": effect.code}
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
        first = {"rgb_color": list(effect.colors[0]), "brightness_pct": 100}
        await self.call("light", "turn_on", {ATTR_ENTITY_ID: colors, **first})
        while time.monotonic() < end:
            for step in steps:
                data = {ATTR_ENTITY_ID: colors, "rgb_color": list(step)}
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

    def _ambience_sides(self, bulbs: list[str], fading: set[str]) -> dict:
        """Give each bulb its side and its rank among that side's like bulbs."""
        chosen = set(self._expand(self.config.get(CONF_OPPONENT_LIGHTS) or []))
        both = len(self._scheme[0]) == 2
        result: dict[str, tuple[int, int]] = {}
        ranks: dict[tuple[bool, int], int] = {}
        # Bulbs that fade first, so both teams show with one of each kind.
        for i, light in enumerate(sorted(bulbs, key=lambda b: b not in fading)):
            side = 0
            if both:
                side = int(light in chosen) if chosen else i % 2
            kind = (light in fading, side)
            result[light] = (side, ranks.get(kind, 0))
            ranks[kind] = result[light][1] + 1
        return result

    async def paint(self, sides: list, speed: int) -> bool:
        """Colour the bulbs once each, so a change made by hand is kept.

        sides holds one or two (team name, palette). Returns whether any bulb
        shows the ambience.
        """
        async with self.lock:
            await self._paint((sides, speed))
        return bool(self._painted)

    async def _paint(self, scheme: tuple) -> None:
        if scheme != self._scheme:
            self._scheme = scheme
            self._painted.clear()
        bulbs = self._bulbs()
        now = self._capture([light for light in bulbs if light not in self._painted])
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
            await self._store.async_save(
                {
                    "states": [s.as_dict() for s in self.ambient.states.values()],
                    "codes": self.ambient.codes,
                    "before": self.ambient.before,
                }
            )
        self._painted.update(now.states)
        # Bulbs with their own scene engine fade; the others hold one colour.
        fading = {light for light in bulbs if self._can_fade(light)}
        ranks = self._ambience_sides(bulbs, fading)
        sides, speed = scheme
        leaving = [
            light
            for light, state in now.states.items()
            if state.attributes.get("effect") == SCENE
            and (light not in now.codes or len(sides[ranks[light][0]][1]) < 2)
        ]
        if leaving:
            # Tuya Local only leaves a scene for a colour by way of off.
            await self.call("light", "turn_off", {ATTR_ENTITY_ID: leaving})
            await asyncio.sleep(1)
        calls = []
        for light, state in now.states.items():
            side, rank = ranks[light]
            team, palette = sides[side]
            if light in now.codes and len(palette) > 1:
                code = fade(palette, speed, _level(self.ambient.states[light]))
                calls.append(self._play_scene(light, now.codes[light], code))
                continue
            colors = dominants(team, palette)
            data = {
                ATTR_ENTITY_ID: light,
                "rgb_color": list(colors[rank % len(colors)]),
            }
            if state.state != STATE_ON:
                data["brightness_pct"] = DEFAULT_BRIGHTNESS
            calls.append(self.call("light", "turn_on", data))
        await asyncio.gather(*calls)

    def _can_fade(self, light: str) -> bool:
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
            self._scheme = None
            if self.ambient is None:
                return
            playing = []
            for light in list(self.ambient.states):
                state = self.hass.states.get(light)
                if state and state.state == STATE_OFF:
                    del self.ambient.states[light]  # turned off by hand: stays off
                elif state and state.attributes.get("effect") == SCENE:
                    playing.append(light)
            if self.ambient.states:
                await self._restore(self.ambient, playing)
            self.ambient = None
            await self._store.async_remove()
