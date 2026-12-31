"""Follow the chosen game and light things up when the TV shows it."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import espn
from .colors import NO_COLOR, PICKS, WHITE, name_of
from .const import (
    AMBIENCE_BOTH,
    AMBIENCE_NONE,
    CONF_FIELD_GOALS,
    CONF_PHONE,
    DEFAULT_DELAY,
    DEFAULT_FADE_SPEED,
    DEFAULT_INTENSITY,
    DEFAULT_MARGIN,
    DEFAULT_TEAMS,
    DOMAIN,
    EFFECT_TEAM,
    MAX_DELAY,
    NEUTRAL,
    NO_GAME,
    PENALTY_SECONDS,
)
from .effects import Look, build, look
from .lights import Lights

_LOGGER = logging.getLogger(__name__)

LIVE_POLL = 5
SOON_POLL = 20
IDLE_POLL = 600
ERROR_POLL = 60
LIST_POLL = 1800
SOON = timedelta(minutes=10)
STALE = timedelta(minutes=3)
PREVIEW_SECONDS = 30
DEMO_TEAMS = ("Bruins", "Canadiens")  # the opponent, to try colours without a game
CALIBRATION_TIMEOUT = 180
CLOCK_FALLBACK = 60
DEFAULT_LAG = 15  # seconds ESPN takes, until measured
SAME_GOAL = timedelta(minutes=5)
SAME_PENALTY = timedelta(seconds=20)
LATE_GOAL = 90
LATE_PENALTY = 30


@dataclass
class Goal:
    """A goal, as told by the board, by the plays, or by both."""

    team: str
    score: int
    seen: datetime
    at: datetime  # when it happened, or our best guess
    exact: bool
    on_board: bool = False


@dataclass(frozen=True)
class Resume:
    """The game to go back to after a restart."""

    league: str
    event_id: str
    day: str
    label: str
    side: str


class SportLights:
    """State and behaviour shared by the entities."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.config = {**entry.data, **entry.options}
        self.lights = Lights(hass, self.config)
        # Choices
        self.game: espn.Game | None = None
        self.side = NEUTRAL
        self.ambience = AMBIENCE_NONE
        self.effect = EFFECT_TEAM
        self.opponent_goals = False
        self.penalty_light = True
        self.delay = DEFAULT_DELAY
        self.margin = DEFAULT_MARGIN
        self.fade_speed = DEFAULT_FADE_SPEED
        self.intensity = DEFAULT_INTENSITY
        self.editing = DEFAULT_TEAMS[0]  # the team whose colours are being picked
        self._custom: dict[str, list] = {}  # team -> colours picked by hand
        self._custom_store: Store[dict] = Store(hass, 1, f"{DOMAIN}.colors")
        # What ESPN says
        self.games: list[espn.Game] = []
        self.reachable = True
        self._resume: Resume | None = None
        self._plays: espn.Plays | None = None
        self._plays_ok = False
        self._first_plays = True
        self._read_at = dt_util.utcnow()
        self._best: dict[str, int] = {}
        self._goals: list[Goal] = []
        self._penalties: list[datetime] = []
        self._known: set[str] = set()
        self._lags: deque[float] = deque(maxlen=20)
        # Machinery
        self._listeners: list[Callable[[], None]] = []
        self._timer: CALLBACK_TYPE | None = None
        self._list_timer: CALLBACK_TYPE | None = None
        self._tasks: set[asyncio.Task] = set()
        self._events: set[asyncio.Task] = set()
        self._ending: asyncio.Task | None = None
        self._preview: asyncio.Task | None = None
        self._preview_until = 0.0
        self._calibration: asyncio.Task | None = None
        self._poll_lock = asyncio.Lock()
        self._pressed = asyncio.Event()
        self._mark: asyncio.Future[tuple[datetime, str]] | None = None
        self._board_clock: tuple[datetime, str | None, datetime] | None = None
        self._started = False
        self._unfollow: CALLBACK_TYPE | None = None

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

    def _label(self, game: espn.Game) -> str:
        return game.label(dt_util.get_default_time_zone())

    @property
    def game_label(self) -> str:
        """Return the chosen game as listed."""
        if self.game:
            return self._label(self.game)
        return self._resume.label if self._resume else NO_GAME

    @property
    def game_options(self) -> list[str]:
        """Return the games to choose from, the chosen one always included."""
        labels = [NO_GAME, *(self._label(game) for game in self.games)]
        return list(dict.fromkeys([*labels, self.game_label]))

    @property
    def side_options(self) -> list[str]:
        """Return who can be cheered for."""
        if self.game:
            return [NEUTRAL, *(team.short for team in self.game.teams)]
        return list(dict.fromkeys([NEUTRAL, self.side]))

    @property
    def memory(self) -> dict[str, str]:
        """Return what is needed to find the game again after a restart."""
        if self.game:
            game = self.game
            return {"league": game.league, "event_id": game.event_id, "day": game.day}
        if back := self._resume:
            return {"league": back.league, "event_id": back.event_id, "day": back.day}
        return {}

    @property
    def lag(self) -> int | None:
        """Return how many seconds ESPN has been taking."""
        return round(median(self._lags)) if self._lags else None

    @property
    def status(self) -> str:
        """Describe the game without its score, which would spoil it."""
        if not self.reachable:
            return "ESPN inaccessible"
        if self._resume:
            return "Recherche du match"
        if self.game is None:
            return "Aucun match choisi"
        if self.game.state == "in":
            return "En cours"
        if self.game.state == "post":
            return "Terminé"
        local = dt_util.as_local(self.game.start)
        return f"Commence à {local.hour} h {local:%M}"

    @property
    def _behind(self) -> timedelta:
        """Return how long after a play its light goes on."""
        return timedelta(seconds=self.delay + self.margin)

    @property
    def _mine(self) -> espn.Team | None:
        """Return the team cheered for; None when neutral."""
        teams = self.game.teams if self.game else ()
        return next((team for team in teams if team.short == self.side), None)

    # Life cycle

    async def load(self) -> None:
        """Recall what is kept on disk."""
        await self.lights.load()
        for team, colors in (await self._custom_store.async_load() or {}).items():
            self._custom[team] = [c if c == WHITE else tuple(c) for c in colors]

    @callback
    def start(self, _hass: HomeAssistant) -> None:
        """Begin once Home Assistant runs and the bulbs are there."""
        self._started = True
        self.lights.enable_scene_codes()
        self._unfollow = self.lights.follow_dimmers(self.refresh_ambience)
        self.refresh_ambience()
        self._spawn(self._list_games(), "games")

    async def stop(self) -> None:
        """Cancel everything; whatever plays still restores the lights."""
        for timer in (self._timer, self._list_timer):
            if timer:
                timer()
        self._timer = self._list_timer = None
        if self._unfollow:
            self._unfollow()
            self._unfollow = None
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.lights.end()

    def _spawn(self, coro, name: str) -> asyncio.Task:
        task = self.hass.async_create_background_task(coro, f"sport_lights {name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # Choosing

    async def _list_games(self, _now=None) -> None:
        wait = LIST_POLL
        try:
            self.games = await espn.upcoming(
                async_get_clientsession(self.hass), dt_util.utcnow()
            )
        except Exception as err:  # noqa: BLE001 - whatever ESPN does, try again
            _LOGGER.warning("Cannot list the games: %s", err)
            wait = ERROR_POLL
            if self.game is None:
                self.reachable = False
        else:
            if self.game is None:
                self.reachable = True
        if self._list_timer:
            self._list_timer()

        @callback
        def again(_now) -> None:
            self._list_timer = None
            self._spawn(self._list_games(), "games")

        self._list_timer = async_call_later(self.hass, wait, again)
        self._changed()

    @callback
    def choose_game(self, label: str) -> None:
        """Follow the game with this label, or none."""
        if label != NO_GAME and label == self.game_label:
            return
        game = next((g for g in self.games if self._label(g) == label), None)
        self._follow(game)

    @callback
    def resume(self, back: Resume) -> None:
        """Go back to the game followed before a restart."""
        self._follow(None, back)

    @callback
    def choose_side(self, side: str) -> None:
        """Cheer for a team, or for the show."""
        self.side = side
        self._edit_mine()
        self._changed()
        self.refresh_ambience()

    @callback
    def _follow(self, game: espn.Game | None, back: Resume | None = None) -> None:
        for task in (*self._events, self._ending, self._calibration):
            if task:
                task.cancel()
        self._ending = None
        self._resume = back
        self._take(game)
        self.side = back.side if back else self._favourite(game)
        self._edit_mine()
        self.reachable = True
        if self._timer:
            self._timer()
            self._timer = None
        self._changed()
        self.refresh_ambience()
        if game or back:
            self._spawn(self.poll(), "game")
        elif self._started:
            self._spawn(self._list_games(), "games")

    def _edit_mine(self) -> None:
        if mine := self._mine:
            self.editing = mine.name

    def _take(self, game: espn.Game | None) -> None:
        """Start afresh with a game; its score so far is no news."""
        self.game = game
        self._plays = None
        self._plays_ok = False
        self._first_plays = True
        self._read_at = dt_util.utcnow()
        self._best = {team.id: team.score or 0 for team in game.teams} if game else {}
        self._goals.clear()
        self._penalties.clear()
        self._known.clear()
        self._lags.clear()

    @staticmethod
    def _favourite(game: espn.Game | None) -> str:
        teams = game.teams if game else ()
        liked = [team.short for team in teams if team.name in DEFAULT_TEAMS]
        return liked[0] if len(liked) == 1 else NEUTRAL

    # Following

    async def poll(self) -> None:
        """Read the game and plan the next reading."""
        async with self._poll_lock:
            game, back = self.game, self._resume
            if game is None and back is None:
                return
            session = async_get_clientsession(self.hass)
            target = game or back
            plays: list[espn.Play] | None = None
            wait = LIVE_POLL * 2 if game and game.state == "in" else ERROR_POLL
            try:
                now = dt_util.utcnow()
                reading = espn.follow(
                    session, target.league, target.day, target.event_id
                )
                if game and (game.state == "in" or now >= game.start):
                    new, plays = await asyncio.gather(reading, self._read_plays(game))
                else:
                    new = await reading
            except Exception as err:  # noqa: BLE001 - whatever ESPN does, go on
                if self.reachable:
                    _LOGGER.warning("Cannot read the game: %s", err)
                if (self.game, self._resume) != (game, back):
                    return
                self.reachable = False
            else:
                if (self.game, self._resume) != (game, back):
                    return  # the newer choice does its own reading
                self.reachable = True
                if new is None:
                    self._follow(None)
                    return
                if back:
                    self._resume = None
                    self._take(new)
                    self._edit_mine()
                    self.refresh_ambience()
                else:
                    self.game = new
                    self._hear_plays(plays)
                    self._hear_board(game, new)
                if new.state == "post" and not self._ending:
                    self._ending = self._spawn(self._after_game(), "ending")
                wait = self._interval(new)
                if self.ambience != AMBIENCE_NONE:
                    self.refresh_ambience()  # for bulbs that came back since
            if self._timer:
                self._timer()
            self._timer = async_call_later(self.hass, wait, self._due)
            self._changed()

    @callback
    def _due(self, _now) -> None:
        self._timer = None
        self._spawn(self.poll(), "game")

    @staticmethod
    def _interval(game: espn.Game) -> float:
        if game.state == "in":
            return LIVE_POLL
        if game.state == "post":
            return IDLE_POLL
        left = (game.start - SOON - dt_util.utcnow()).total_seconds()
        return SOON_POLL if left <= 0 else min(IDLE_POLL, max(SOON_POLL, left))

    async def _read_plays(self, game: espn.Game) -> list[espn.Play] | None:
        """Read the plays; the board alone will do if they cannot be had."""
        if self._plays is None:
            self._plays = espn.Plays(async_get_clientsession(self.hass), game)
        try:
            plays = await self._plays.read()
        except Exception as err:  # noqa: BLE001 - never lose the board over this
            if self._plays_ok:
                _LOGGER.warning("Cannot read the plays: %s", err)
            self._plays_ok = False
            return None
        self._plays_ok = bool(plays)
        return plays

    async def _after_game(self) -> None:
        """Once the TV shows the end, put everything away."""
        await asyncio.sleep(self._behind.total_seconds() + 2)
        if self.game and self.game.state == "post":
            self._ending = None  # letting go of the game cancels it, and this is it
            self._follow(None)
        else:
            self._ending = None

    # Goals and penalties

    @callback
    def _hear_plays(self, plays: list[espn.Play] | None) -> None:
        if plays is None or self.game is None:
            return
        now = dt_util.utcnow()
        first, self._first_plays = self._first_plays, False
        clock_before, score_before = None, None
        for play in plays:
            fresh = play.id not in self._known
            self._known.add(play.id)
            at = play.at or now - timedelta(seconds=self.lag or DEFAULT_LAG)
            if fresh and not first and play.at:
                took = (now - play.at).total_seconds()
                if 0 <= took < 300:
                    self._lags.append(took)
                if play.clock != clock_before and took < 120:
                    self._offer_mark(play)
            clock_before = play.clock
            scorer = self._scorer(play, score_before)
            score_before = play.score
            # Joining midway: only what the TV has yet to show is news.
            if first and at + self._behind <= now:
                if scorer:
                    self._known.add(f"goal {play.id}")
                if play.penalty:
                    self._known.add(f"penalty {play.id}")
                continue
            if scorer and f"goal {play.id}" not in self._known:
                self._known.add(f"goal {play.id}")
                self._goal_play(play, scorer, at, now)
            # An amended play can turn into a penalty later on.
            if play.penalty and f"penalty {play.id}" not in self._known:
                self._known.add(f"penalty {play.id}")
                self._penalty(at)

    @callback
    def _hear_board(self, old: espn.Game, new: espn.Game) -> None:
        # After sleeping through part of a game, old goals are no news.
        now = dt_util.utcnow()
        stale = now - self._read_at > STALE
        self._read_at = now
        guess = now - timedelta(seconds=self.lag or DEFAULT_LAG)
        if new.state == "in" and (old.period, old.clock) != (new.period, new.clock):
            self._board_clock = (guess, new.clock, now)
        for before, after in zip(old.teams, new.teams, strict=True):
            if before.score is None or after.score is None or old.state == "post":
                continue
            best = self._best.get(after.id, 0)
            if not stale and self._scored(before.score, after.score, best):
                known = self._same_goal(after.id, after.score, now, on_board=False)
                if known:
                    known.on_board = True
                else:
                    goal = Goal(after.id, after.score, now, guess, False, True)
                    self._announce(goal)
            self._best[after.id] = max(best, after.score)
        key = f"penalty {new.penalty_id}"
        if not self._plays_ok and new.penalty_id and key not in self._known:
            self._known.add(key)
            if old.penalty_id != new.penalty_id and not stale:
                self._penalty(guess)

    def _least(self) -> int:
        """Return how many points at once call for a flash."""
        if self.game.sport == "hockey":
            return 1
        return 3 if self.config.get(CONF_FIELD_GOALS) else 6

    def _scored(self, before: int, after: int, best: int) -> bool:
        if after - before < self._least():
            return False
        # A feed hiccup (3, 0, 3) is not a goal; one scored again after a
        # refused goal (3, 2, 3) is.
        return after > best or before >= best - (
            1 if self.game.sport == "hockey" else 8
        )

    def _same_goal(
        self, team: str, score: int, now: datetime, *, on_board: bool
    ) -> Goal | None:
        """Find a goal known from the other source and not yet matched."""
        gap = 0 if self.game.sport == "hockey" else 2  # the extra point
        for goal in reversed(self._goals):
            if (
                goal.team == team
                and abs(goal.score - score) <= gap
                and now - goal.seen < SAME_GOAL
                and (not goal.exact if on_board else not goal.on_board)
            ):
                return goal
        return None

    def _scorer(self, play: espn.Play, before: dict | None) -> str | None:
        """Tell which side a play gave points to: home, away or none."""
        if not play.points:
            return None
        for where in ("home", "away"):
            # The score tells it best: a team can score on the other's play.
            if before and (play.score[where] or 0) > (before[where] or 0):
                return where
        if play.team_id == self.game.home.id:
            return "home"
        return "away" if play.team_id == self.game.away.id else None

    @callback
    def _goal_play(
        self, play: espn.Play, where: str, at: datetime, now: datetime
    ) -> None:
        if play.points < self._least():
            return
        team = getattr(self.game, where)
        score = play.score[where] or 0
        if goal := self._same_goal(team.id, score, now, on_board=True):
            goal.at, goal.exact = at, True  # its waiting task sees the change
        else:
            self._announce(Goal(team.id, score, now, at, True))

    @callback
    def _announce(self, goal: Goal) -> None:
        self._goals.append(goal)
        self._event(self._light_goal(goal), "goal")

    @callback
    def _event(self, coro, name: str) -> None:
        task = self._spawn(coro, name)
        self._events.add(task)
        task.add_done_callback(self._events.discard)

    async def _until_on_tv(self, moment: Callable[[], datetime]) -> float:
        """Wait for the TV to get there; return how late we are.

        The moment and the delay may both be corrected while waiting.
        """
        while True:
            due = moment() + self._behind
            left = (due - dt_util.utcnow()).total_seconds()
            if left <= 0:
                break
            await asyncio.sleep(min(left, 1))
        # From here on, choosing another game must not cut the light short.
        if task := asyncio.current_task():
            self._events.discard(task)
        return -left

    async def _light_goal(self, goal: Goal) -> None:
        late = await self._until_on_tv(lambda: goal.at)
        if self.game is None or late > LATE_GOAL:
            return
        mine = self._mine
        if mine and mine.id != goal.team and not self.opponent_goals:
            return
        for team in self.game.teams:
            if team.id == goal.team:
                await self._flash(team)

    async def _flash(self, team: espn.Team) -> str:
        custom = self._custom.get(team.name)
        effect = build(team.name, self.effect, team.colors, custom)
        return await self.lights.flash(team.short, effect)

    @callback
    def _penalty(self, at: datetime) -> None:
        # Several penalties on one whistle are one light.
        if any(abs(at - other) < SAME_PENALTY for other in self._penalties):
            return
        self._penalties.append(at)
        self._event(self._light_penalty(at), "penalty")

    async def _light_penalty(self, at: datetime) -> None:
        late = await self._until_on_tv(lambda: at)
        if self.game and self.penalty_light and late <= LATE_PENALTY:
            await self.lights.alert(PENALTY_SECONDS[self.game.sport])

    # Ambience

    def _look(self, name: str, reported: list[str]) -> Look:
        return look(name, reported, self._custom.get(name))

    def _sides(self) -> tuple[list[Look], bool]:
        """Return the looks of one's own team and of the opponent.

        Also tell whether lamps left on automatic show both.
        """
        if self.game is None:
            first = self.editing
            other = next(name for name in DEMO_TEAMS if name != first)
            both = self.ambience == AMBIENCE_BOTH
            return [self._look(name, []) for name in (first, other)], both
        mine = self._mine
        teams = list(self.game.teams)
        if mine:
            teams.sort(key=lambda team: team.id != mine.id)
        both = mine is None or self.ambience == AMBIENCE_BOTH
        return [self._look(team.name, team.colors) for team in teams], both

    @callback
    def refresh_ambience(self) -> None:
        """Bring the lights in line with the choices."""
        self._spawn(self._sync_ambience(), "ambience")

    async def _sync_ambience(self) -> None:
        if not self._started:
            return
        previewing = self._preview is not None and not self._preview.done()
        if previewing or (self.ambience != AMBIENCE_NONE and self.game):
            await self.lights.paint(*self._sides(), self.fade_speed, self.intensity)
        elif self.ambience == AMBIENCE_NONE or not self._resume:
            await self.lights.end()

    # Buttons

    async def test_goal(self) -> None:
        """Flash now, over the ambience if it is on, and report on the phone."""
        if self.game:
            message = await self._flash(self._mine or self.game.home)
        else:
            name = self.editing
            effect = build(name, self.effect, [], self._custom.get(name))
            message = await self.lights.flash(name, effect)
        await self.notify("Test but", message)

    async def test_penalty(self) -> None:
        """Show the penalty light now."""
        sport = self.game.sport if self.game else "football"
        await self.lights.alert(PENALTY_SECONDS[sport])

    async def test_ambience(self) -> None:
        """Show the ambience for a while, or stop showing it."""
        if self._preview and not self._preview.done():
            self._preview.cancel()
        elif self.game and self.ambience != AMBIENCE_NONE:
            await self.notify("Test ambiance", "Elle est déjà allumée.")
        else:
            self._start_preview(announce=True)

    @callback
    def choose_role(self, light: str, role: str) -> None:
        """Change what a lamp shows, and show it at once."""
        self.lights.roles[light] = role
        self._show_choice()

    @callback
    def dim(self, percent: int) -> None:
        """Set the brightness of the whole ambience."""
        self.intensity = percent
        self.lights.dim_all()
        self._show_choice()

    @callback
    def _show_choice(self) -> None:
        """Show a colour just picked, for a while if no game is on."""
        self._changed()
        showing = self.game and self.ambience != AMBIENCE_NONE
        if not showing and (self._preview is None or self._preview.done()):
            self._start_preview(announce=False)
            return
        self._preview_until = self.hass.loop.time() + PREVIEW_SECONDS
        self.refresh_ambience()

    @callback
    def _start_preview(self, *, announce: bool) -> None:
        self._preview_until = self.hass.loop.time() + PREVIEW_SECONDS
        self._preview = self._spawn(self._show_ambience(announce), "preview")

    async def _show_ambience(self, announce: bool) -> None:
        try:
            shown = await self.lights.paint(
                *self._sides(), self.fade_speed, self.intensity
            )
            message = "Aucune lumière disponible."
            if shown:
                message = f"{PREVIEW_SECONDS} secondes. Pèse encore pour arrêter."
            if announce:
                await self.notify("Test ambiance", message)
            # Each lamp changed meanwhile pushes the end back.
            while (left := self._preview_until - self.hass.loop.time()) > 0:
                await asyncio.sleep(left)
        finally:
            self._preview = None
            await self._sync_ambience()

    # Team colours

    @property
    def team_colors(self) -> list[str]:
        """Return the names of the three colours of the team being edited."""
        names = [name_of(color) for color in self._look(self.editing, []).shades]
        return [*names, NO_COLOR, NO_COLOR][:3]

    @callback
    def edit_team(self, team: str) -> None:
        """Pick colours for another team."""
        self.editing = team
        self._show_choice()

    async def pick_color(self, place: int, name: str) -> None:
        """Change one colour of the team being edited."""
        colors: list = [*self._look(self.editing, []).shades, None, None][:3]
        colors[place] = PICKS.get(name)
        kept = [color for color in colors if color is not None]
        if kept:
            await self._keep_colors(kept)

    async def reset_colors(self) -> None:
        """Go back to the team's own colours."""
        await self._keep_colors(None)

    async def _keep_colors(self, colors: list | None) -> None:
        if colors:
            self._custom[self.editing] = colors
        else:
            self._custom.pop(self.editing, None)
        self._show_choice()
        await self._custom_store.async_save(self._custom)

    @callback
    def shift(self, seconds: int) -> None:
        """Move the lights a little later or sooner."""
        self.delay = min(MAX_DELAY, max(0, self.delay + seconds))
        self._changed()

    # Calibration

    @callback
    def _offer_mark(self, play: espn.Play) -> None:
        """Use a play as calibration mark if the TV clock tells it apart."""
        if self._mark is None or self._mark.done() or not play.clock:
            return
        kind = play.kind.lower()
        if any(
            word in kind for word in ("face", "period", "timeout", "end", "warning")
        ):
            return
        if self.game.sport == "football":
            where = f"quand le jeu part à {play.clock} (quart {play.period})"
        else:
            if (play.period or 9) > 3:
                return
            # ESPN counts hockey clocks up, TV counts them down.
            minutes, _, seconds = play.clock.partition(":")
            left = 1200 - int(minutes) * 60 - int(seconds)
            clock = f"{left // 60}:{left % 60:02}"
            where = f"quand ta télé affiche {clock} (période {play.period})"
        self._mark.set_result((play.at, where))

    async def calibrate(self) -> None:
        """Start measuring the TV delay, or finish on the second press."""
        if self._calibration and not self._calibration.done():
            self._pressed.set()
            return
        if self.game is None or self.game.state != "in":
            await self.notify(
                "Calibration", "Choisis ton match et attends qu'il commence."
            )
            return
        self._pressed.clear()
        self._calibration = self._spawn(self._measure(), "calibration")

    async def _measure(self) -> None:
        self._mark = self.hass.loop.create_future()
        self._board_clock = None
        try:
            async with asyncio.timeout(CALIBRATION_TIMEOUT):
                at, where = await self._next_mark()
            self._pressed.clear()  # an impatient second press does not count
            await self.notify("Calibration", f"Pèse encore sur Calibrer {where}.")
            async with asyncio.timeout(CALIBRATION_TIMEOUT):
                await self._pressed.wait()
        except TimeoutError:
            await self.notify(
                "Calibration",
                "Annulée, le délai n'a pas changé. Si ta télé avait déjà passé"
                " ce moment-là, réessaie.",
            )
            return
        finally:
            self._mark = None
        self.delay = round((dt_util.utcnow() - at).total_seconds())
        self.shift(0)
        message = f"Délai réglé à {self.delay} s, plus {self.margin} s de marge."
        if self.lag is not None and self.lag > self.delay + self.margin:
            message += (
                f" ESPN prend environ {self.lag} s, donc les lumières"
                " vont arriver un peu en retard."
            )
        await self.notify("Calibration", message)

    async def _next_mark(self) -> tuple[datetime, str]:
        """Return the next play to look for on TV, or else a clock reading."""
        try:
            async with asyncio.timeout(CLOCK_FALLBACK):
                return await asyncio.shield(self._mark)
        except TimeoutError:
            pass
        since = dt_util.utcnow()
        while not (self._board_clock and self._board_clock[2] > since):
            if self._mark.done():
                return self._mark.result()
            await asyncio.sleep(0.5)
        at, clock, _ = self._board_clock
        return at, f"quand ta télé affiche {clock}"

    async def notify(self, title: str, message: str) -> None:
        """Send a phone notification, if a phone was chosen."""
        if phone := self.config.get(CONF_PHONE):
            await self.lights.call(
                "notify",
                "send_message",
                {ATTR_ENTITY_ID: phone, "title": title, "message": message},
            )
