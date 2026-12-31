"""Follow the chosen team and flash the lights when it scores."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.state import async_reproduce_state
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import espn
from .const import (
    AMBIENCE_BOTH,
    AMBIENCE_NONE,
    CALIBRATION_MARGIN,
    CONF_FIELD_GOALS,
    CONF_LIGHTS,
    CONF_OPPONENT_LIGHTS,
    CONF_PHONE,
    CONF_STOP_AFTER,
    CONF_TEAMS,
    DEFAULT_DELAY,
    DEFAULT_FADE_SPEED,
    DEFAULT_TEAMS,
    DOMAIN,
    EFFECT_TEAM,
    FLASH_SECONDS,
    MAX_DELAY,
    NO_TEAM,
    TEAMS,
)
from .effects import Effect, ambience, build, dominants, fade

_LOGGER = logging.getLogger(__name__)

LIVE_POLL = 5
SOON_POLL = 20
IDLE_POLL = 600
ERROR_POLL = 60
SOON = timedelta(minutes=10)
STALE = timedelta(minutes=3)
CALL_TIMEOUT = 15
CALIBRATION_TIMEOUT = 180
SCENE = "Scene"
PREVIEW_SECONDS = 30
AMBIENCE_BRIGHTNESS = 50


@dataclass
class Saved:
    """How bulbs were, and the scene recipes they held."""

    states: dict[str, State] = field(default_factory=dict)
    codes: dict[str, str] = field(default_factory=dict)  # light -> text entity
    before: dict[str, str] = field(default_factory=dict)  # light -> recipe


def _scores(game: espn.Game) -> dict[str, int | None]:
    other = game.opponent
    return {"own": game.score, "opponent": other.score if other else None}


class SportLights:
    """State and behaviour shared by the entities."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.config = {**entry.data, **entry.options}
        self.team = NO_TEAM
        self.effect = EFFECT_TEAM
        self.delay = DEFAULT_DELAY
        self.game: espn.Game | None = None
        self.colors: list[str] = []
        self.reachable = True
        self.opponent_goals = False
        self._read_at = dt_util.utcnow()
        self._best = {"own": 0, "opponent": 0}
        self._listeners: list[Callable[[], None]] = []
        self._timer: CALLBACK_TYPE | None = None
        self._tasks: set[asyncio.Task] = set()
        self._goals: set[asyncio.Task] = set()
        self._flash_lock = asyncio.Lock()
        self._poll_lock = asyncio.Lock()
        self._clock_moved = asyncio.Event()
        self._pressed = asyncio.Event()
        self._calibration: asyncio.Task | None = None
        self.ambience = AMBIENCE_NONE
        self.fade_speed = DEFAULT_FADE_SPEED
        self._started = False
        self._looked = False
        self._previewing = False
        self._preview: asyncio.Task | None = None
        self._ambient: Saved | None = None
        self._painted: set[str] = set()
        self._scheme: tuple | None = None
        self._ending: asyncio.Task | None = None
        self._store: Store[dict] = Store(hass, 1, f"{DOMAIN}.ambience")

    # Entities

    @callback
    def listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call listener after every change."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()

    @property
    def teams(self) -> list[str]:
        """Return the teams offered by the selector."""
        return [t for t in self.config.get(CONF_TEAMS, DEFAULT_TEAMS) if t in TEAMS]

    # Life cycle

    async def load(self) -> None:
        """Recall how the bulbs were if we stopped during the ambience."""
        if data := await self._store.async_load():
            states = [State.from_dict(item) for item in data["states"]]
            self._ambient = Saved(
                {state.entity_id: state for state in states if state},
                data["codes"],
                data["before"],
            )

    @callback
    def start(self, _hass: HomeAssistant) -> None:
        """Prepare the bulbs once Home Assistant runs."""
        self._started = True
        self._spawn(self._sync_ambience(), "ambience")
        self._enable_scene_codes()

    async def stop(self) -> None:
        """Cancel everything; a flash in progress still restores the lights."""
        if self._timer:
            self._timer()
            self._timer = None
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        async with self._flash_lock:
            await self._end_ambience()

    def _spawn(self, coro, name: str) -> asyncio.Task:
        task = self.hass.async_create_background_task(coro, f"sport_lights {name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # Following a team

    @callback
    def choose(self, team: str, *, announce: bool = True) -> None:
        """Follow another team, or none."""
        for task in list(self._goals):
            task.cancel()
        self.team = team
        self.game = None
        self._looked = False
        self.colors = []
        self.reachable = True
        if self._timer:
            self._timer()
            self._timer = None
        self._changed()
        if self._ending:
            self._ending.cancel()
            self._ending = None
        self.refresh_ambience()
        if team in TEAMS:
            self._spawn(self._first_look(team, announce), "team")

    async def _first_look(self, team: str, announce: bool) -> None:
        await self.poll()
        if announce and team == self.team:
            await self.notify(team, self.status)

    @property
    def opponent(self) -> str | None:
        """Return the other team's name, as in our own list when it is there."""
        if self.team not in TEAMS or not self.game or not self.game.opponent:
            return None
        other = self.game.opponent
        key = (*TEAMS[self.team][:2], other.abbr)
        return next((name for name, team in TEAMS.items() if team == key), other.name)

    @property
    def status(self) -> str:
        """Describe the game without its score, which would spoil it."""
        if self.team not in TEAMS:
            return "Aucune équipe choisie"
        if not self.reachable:
            return "Pointage inaccessible"
        game = self.game
        if game is None:
            return "Aucun match prévu"
        versus = f" contre {self.opponent}" if self.opponent else ""
        if game.state == "in":
            return f"Match en cours{versus}"
        if game.state == "post":
            return "Match terminé"
        if game.start is None:
            return "Match à venir"
        local = dt_util.as_local(game.start)
        return f"Prochain match{versus} : {local:%d/%m} à {local.hour} h {local:%M}"

    async def poll(self, _now=None) -> None:
        """Read the scoreboard and plan the next reading."""
        async with self._poll_lock:
            team = self.team
            if team not in TEAMS:
                return
            live = self.game.event_id if self.game and self.game.state == "in" else None
            wait = ERROR_POLL
            try:
                snapshot = await espn.fetch(
                    async_get_clientsession(self.hass), *TEAMS[team], live_event=live
                )
            except Exception as err:  # noqa: BLE001 - whatever ESPN does, keep following
                if self.reachable:
                    _LOGGER.warning("Cannot read the %s score: %s", team, err)
                if team == self.team:
                    self.reachable = False
                if live:
                    wait = LIVE_POLL * 2
            else:
                if team == self.team:
                    self.reachable = True
                    self._looked = True
                    self._update(snapshot)
                    wait = self._interval()
                    self._follow_ambience(ended=bool(live) and not self._live)
            if team != self.team:
                return  # the newer choice does its own reading
            if self._timer:
                self._timer()
            self._timer = async_call_later(self.hass, wait, self._due)
            self._changed()

    @property
    def _live(self) -> bool:
        return self.game is not None and self.game.state == "in"

    @callback
    def _due(self, _now) -> None:
        self._timer = None
        self._spawn(self.poll(), "score")

    def _interval(self) -> float:
        game = self.game
        if game is None or game.state == "post":
            return IDLE_POLL
        if game.state == "in":
            return LIVE_POLL
        if game.start is None:
            return IDLE_POLL
        left = (game.start - SOON - dt_util.utcnow()).total_seconds()
        return SOON_POLL if left <= 0 else min(IDLE_POLL, max(SOON_POLL, left))

    @callback
    def _update(self, snapshot: espn.Snapshot) -> None:
        old, new = self.game, snapshot.game
        # After sleeping through part of a game, old goals are no news.
        now = dt_util.utcnow()
        stale = now - self._read_at > STALE
        self._read_at = now
        self.game = new
        self.colors = snapshot.colors or self.colors
        if new is None:
            return
        if old is None or old.event_id != new.event_id:
            # The first score seen is where counting starts, not a goal.
            self._best = {side: s or 0 for side, s in _scores(new).items()}
            return
        if new.state == "in" and (old.period, old.clock) != (new.period, new.clock):
            self._clock_moved.set()
        if old.state != "in":
            return
        before, after = _scores(old), _scores(new)
        for side in ("own", "opponent"):
            if before[side] is None or after[side] is None:
                continue
            wanted = not stale and (side == "own" or self.opponent_goals)
            if wanted and self._scored(before[side], after[side], self._best[side]):
                self._announce_goal(side == "opponent")
            self._best[side] = max(self._best[side], after[side])

    @callback
    def _announce_goal(self, opponent: bool) -> None:
        task = self._spawn(self._goal(self.team, opponent), "goal")
        self._goals.add(task)
        task.add_done_callback(self._goals.discard)

    def _scored(self, before: int, after: int, best: int) -> bool:
        football = TEAMS[self.team][0] == "football"
        least = (3 if self.config.get(CONF_FIELD_GOALS) else 6) if football else 1
        if after - before < least:
            return False
        # A feed hiccup (3, 0, 3) is not a goal; one scored again after a
        # refused goal (3, 2, 3) is.
        return after > best or before >= best - (8 if football else 1)

    async def _goal(self, team: str, opponent: bool) -> None:
        # Kept now: the game may be over and gone once the wait ends.
        name, colors = team, self.colors
        if opponent and self.game and self.game.opponent:
            name, colors = self.opponent, self.game.opponent.colors
        await asyncio.sleep(self.delay)
        if team == self.team and (self.opponent_goals or not opponent):
            # Past the wait, changing team must not cut the flash short.
            if task := asyncio.current_task():
                self._goals.discard(task)
            await self.flash(name, colors)

    # Lights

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
    def _enable_scene_codes(self) -> None:
        """Turn on the scene code entity Tuya Local leaves disabled."""
        registry = er.async_get(self.hass)
        for light in self._bulbs():
            entry = self._scene_code_entity(light)
            if entry and entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
                registry.async_update_entity(entry.entity_id, disabled_by=None)

    async def _call(self, domain: str, service: str, data: dict) -> None:
        """Call an action; one failing bulb must not stop the others."""
        try:
            async with asyncio.timeout(CALL_TIMEOUT):
                await self.hass.services.async_call(
                    domain, service, data, blocking=True
                )
        except Exception as err:  # noqa: BLE001 - any bulb integration may raise anything
            _LOGGER.warning("%s.%s failed: %r", domain, service, err)

    async def flash(
        self, team: str | None = None, colors_reported: list[str] | None = None
    ) -> str:
        """Play the effect, put the lights back, and say what was used."""
        async with self._flash_lock:
            snapshot = self._capture(self._bulbs())
            saved = snapshot.states
            if not saved:
                return "Aucune lumière disponible."
            if team is None:
                known = self.team in TEAMS
                team = self.team if known else (self.teams or DEFAULT_TEAMS)[0]
                colors_reported = self.colors
            effect = build(team, self.effect, colors_reported or [])
            scenes = list(snapshot.codes)
            colors = [light for light in saved if light not in scenes]
            try:
                await self._play(effect, snapshot.codes, colors)
            finally:
                # Shielded so a reload in the middle never leaves bulbs flashing.
                await asyncio.shield(
                    self.hass.async_create_task(self._restore(snapshot, scenes))
                )
            message = f"{team} : {len(saved)} ampoule(s)."
            if any(self._can_fade(light) for light in colors):
                message += " Tuya Local se prépare encore, réessaie dans une minute."
            return message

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
            await self._call("text", "set_value", texts)
            lights = {ATTR_ENTITY_ID: list(scenes), "effect": SCENE}
            await self._call("light", "turn_on", lights)

    async def _strobe(self, effect: Effect, colors: list[str], end: float) -> None:
        if not colors:
            return
        steps = [
            step
            for color in effect.colors
            for step in ([color, (0, 0, 0)] if effect.blackout else [color])
        ]
        first = {"rgb_color": list(effect.colors[0]), "brightness_pct": 100}
        await self._call("light", "turn_on", {ATTR_ENTITY_ID: colors, **first})
        while time.monotonic() < end:
            for step in steps:
                data = {ATTR_ENTITY_ID: colors, "rgb_color": list(step)}
                # Command and wait start together to keep an even rhythm.
                await asyncio.gather(
                    self._call("light", "turn_on", data), asyncio.sleep(effect.step)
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
        replay = [
            light
            for light, state in saved.states.items()
            if state.state == STATE_ON and state.attributes.get("effect") == SCENE
        ]
        scenes = list(dict.fromkeys([*scenes, *replay]))
        for light in scenes:
            old = saved.before.get(light)
            if light in replay and old not in (
                None,
                "",
                STATE_UNKNOWN,
                STATE_UNAVAILABLE,
            ):
                # It was playing its own scene: give that recipe back.
                await self._call(
                    "text",
                    "set_value",
                    {ATTR_ENTITY_ID: saved.codes[light], "value": old},
                )
        if scenes:
            # Leaving the scene through off forces the old state to be sent.
            await self._call("light", "turn_off", {ATTR_ENTITY_ID: scenes})
            await asyncio.sleep(1)
        if replay:
            # Only the effect: a colour sent along would end the scene.
            await self._call(
                "light", "turn_on", {ATTR_ENTITY_ID: replay, "effect": SCENE}
            )
        steady = [state for light, state in saved.states.items() if light not in replay]
        try:
            async with asyncio.timeout(CALL_TIMEOUT):
                await async_reproduce_state(self.hass, steady)
        except Exception as err:  # noqa: BLE001 - as in _call
            _LOGGER.warning("Lights not fully restored: %r", err)

    # Ambience

    @callback
    def refresh_ambience(self) -> None:
        """Apply a choice just made."""
        self._spawn(self._sync_ambience(), "ambience")

    @callback
    def _follow_ambience(self, *, ended: bool) -> None:
        """Keep up with the game after a reading."""
        if ended:
            # Lights going back early would give the ending away.
            self._ending = self._spawn(self._after_game(), "ending")
        elif (self._ending is None or self._ending.done()) and (
            self.ambience != AMBIENCE_NONE or self._ambient
        ):
            self._spawn(self._sync_ambience(), "ambience")

    async def _after_game(self) -> None:
        """Once the TV shows the end, put everything away."""
        await asyncio.sleep(self.delay + 2)
        await self._sync_ambience()
        if self.config.get(CONF_STOP_AFTER, True) and not self._live:
            self._ending = None  # choosing cancels it, and this is it
            self.choose(NO_TEAM)

    async def _sync_ambience(self) -> None:
        async with self._flash_lock:
            if not self._started:
                return
            if self._previewing:
                await self._paint()  # follow a setting changed during the test
                return
            if self.ambience != AMBIENCE_NONE:
                if self.team in TEAMS and not self._looked:
                    return  # not known yet whether a game is on
                if self._live:
                    await self._paint()
                    return
            await self._end_ambience()

    def _ambience_scheme(self) -> tuple:
        known = self.team in TEAMS
        team = self.team if known else (self.teams or DEFAULT_TEAMS)[0]
        sides = [(team, ambience(team, self.colors))]
        if self.ambience == AMBIENCE_BOTH and self.opponent:
            reported = self.game.opponent.colors
            sides.append((self.opponent, ambience(self.opponent, reported)))
        return sides, self.fade_speed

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

    async def _paint(self) -> None:
        """Colour the bulbs once each, so a change made by hand is kept."""
        scheme = self._ambience_scheme()
        if scheme != self._scheme:
            self._scheme = scheme
            self._painted.clear()
        bulbs = self._bulbs()
        now = self._capture([light for light in bulbs if light not in self._painted])
        if not now.states:
            return
        if self._ambient is None:
            self._ambient = Saved()
        fresh = [light for light in now.states if light not in self._ambient.states]
        for light in fresh:
            self._ambient.states[light] = now.states[light]
            if light in now.codes:
                self._ambient.codes[light] = now.codes[light]
                self._ambient.before[light] = now.before[light]
        if fresh:
            await self._store.async_save(
                {
                    "states": [s.as_dict() for s in self._ambient.states.values()],
                    "codes": self._ambient.codes,
                    "before": self._ambient.before,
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
            if light not in now.codes and state.attributes.get("effect") == SCENE
        ]
        if leaving:
            # Tuya Local only leaves a scene for a colour by way of off.
            await self._call("light", "turn_off", {ATTR_ENTITY_ID: leaving})
            await asyncio.sleep(1)
        calls = []
        for light, state in now.states.items():
            side, rank = ranks[light]
            team, palette = sides[side]
            if light in now.codes and len(palette) > 1:
                was = self._ambient.states[light]
                level = round((was.attributes.get("brightness") or 128) / 255 * 1000)
                code = fade(palette, speed, level)
                calls.append(self._play_scene(light, now.codes[light], code))
                continue
            colors = dominants(team, palette)
            data = {
                ATTR_ENTITY_ID: light,
                "rgb_color": list(colors[rank % len(colors)]),
            }
            if state.state != STATE_ON:
                data["brightness_pct"] = AMBIENCE_BRIGHTNESS
            calls.append(self._call("light", "turn_on", data))
        await asyncio.gather(*calls)

    def _can_fade(self, light: str) -> bool:
        state = self.hass.states.get(light)
        if state and SCENE in (state.attributes.get("effect_list") or []):
            return True
        return self._scene_code_entity(light) is not None

    async def _play_scene(self, light: str, text: str, code: str) -> None:
        await self._call("text", "set_value", {ATTR_ENTITY_ID: text, "value": code})
        await self._call("light", "turn_on", {ATTR_ENTITY_ID: light, "effect": SCENE})

    async def _end_ambience(self) -> None:
        """Put the bulbs back as they were before the ambience."""
        self._painted.clear()
        self._scheme = None
        if self._ambient is None:
            return
        playing = []
        for light in list(self._ambient.states):
            state = self.hass.states.get(light)
            if state and state.state == STATE_OFF:
                del self._ambient.states[light]  # turned off by hand: leave it so
            elif state and state.attributes.get("effect") == SCENE:
                playing.append(light)
        if self._ambient.states:
            await self._restore(self._ambient, playing)
        self._ambient = None
        await self._store.async_remove()

    # Buttons

    async def test_goal(self) -> None:
        """Flash now, over the ambience if it is on, and report on the phone."""
        await self.notify("Test but", await self.flash())

    async def test_ambience(self) -> None:
        """Show the ambience for a while, or stop showing it."""
        if self._preview and not self._preview.done():
            self._preview.cancel()
            return
        if self._live and self.ambience != AMBIENCE_NONE:
            await self.notify("Test ambiance", "Elle est déjà allumée pour le match.")
            return
        self._preview = self._spawn(self._show_ambience(), "preview")

    async def _show_ambience(self) -> None:
        self._previewing = True
        try:
            async with self._flash_lock:
                await self._paint()
            message = f"{PREVIEW_SECONDS} secondes. Pèse encore pour arrêter."
            if not self._painted:
                message = "Aucune lumière disponible."
            elif self.ambience == AMBIENCE_BOTH and not self.opponent:
                message += " Pas d'adversaire connu, donc juste ton équipe."
            await self.notify("Test ambiance", message)
            await asyncio.sleep(PREVIEW_SECONDS)
        finally:
            self._previewing = False
            async with self._flash_lock:
                if not self._live or self.ambience == AMBIENCE_NONE:
                    await self._end_ambience()

    async def calibrate(self) -> None:
        """Start measuring the TV delay, or finish on the second press."""
        if self._calibration and not self._calibration.done():
            self._pressed.set()
            return
        if self.game is None or self.game.state != "in":
            await self.notify(
                "Calibration", "Choisis ton équipe et attends que le match commence."
            )
            return
        self._pressed.clear()
        self._clock_moved.clear()
        self._calibration = self._spawn(self._measure(), "calibration")

    async def _measure(self) -> None:
        try:
            async with asyncio.timeout(CALIBRATION_TIMEOUT):
                await self._clock_moved.wait()
            started = time.monotonic()
            self._pressed.clear()  # an impatient second press does not count
            game = self.game
            if game is None:
                return
            await self.notify(
                "Calibration",
                f"Pèse encore sur Calibrer quand ta télé affiche {game.clock}"
                f" (période ou quart {game.period}).",
            )
            async with asyncio.timeout(CALIBRATION_TIMEOUT):
                await self._pressed.wait()
        except TimeoutError:
            await self.notify("Calibration", "Annulée, le délai n'a pas changé.")
            return
        measured = round(time.monotonic() - started) + CALIBRATION_MARGIN
        self.delay = min(MAX_DELAY, measured)
        self._changed()
        await self.notify("Calibration", f"Délai réglé à {self.delay} secondes.")

    async def notify(self, title: str, message: str) -> None:
        """Send a phone notification, if a phone was chosen."""
        if phone := self.config.get(CONF_PHONE):
            await self._call(
                "notify",
                "send_message",
                {ATTR_ENTITY_ID: phone, "title": title, "message": message},
            )
