"""Read games and plays from ESPN's public pages."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import ALIASES, SPORTS, TEAMS

BASE = "https://site.api.espn.com/apis/site/v2/sports"
CORE = "https://sports.core.api.espn.com/v2/sports"
TIMEOUT = ClientTimeout(total=10)
EASTERN = ZoneInfo("America/New_York")  # how ESPN dates its boards
DAYS = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")
AHEAD = timedelta(hours=24)
PAGE = 25


class EspnError(Exception):
    """ESPN could not be read."""


@dataclass(frozen=True)
class Team:
    """One side of a game."""

    id: str
    name: str  # as in our catalogue, which has its colours
    score: int | None
    colors: list[str] = field(default_factory=list)

    @property
    def short(self) -> str:
        """Drop the city given to tell two leagues' teams apart."""
        return self.name.split(" (")[0]


@dataclass(frozen=True)
class Game:
    """The parts of a game that matter here."""

    league: str
    event_id: str
    state: str  # pre, in, post
    start: datetime
    away: Team
    home: Team
    period: int | None = None
    clock: str | None = None
    penalty_id: str | None = None  # the last play, when it is a penalty

    @property
    def sport(self) -> str:
        return SPORTS[self.league]

    @property
    def teams(self) -> tuple[Team, Team]:
        return (self.away, self.home)

    @property
    def day(self) -> str:
        """Return the date of the board that lists this game."""
        return self.start.astimezone(EASTERN).strftime("%Y%m%d")

    def label(self, zone) -> str:
        """Name the game the same way from its announcement to its end."""
        at = self.start.astimezone(zone)
        when = f"{DAYS[at.weekday()]} {at.hour} h {at:%M}"
        return f"{self.away.short} @ {self.home.short}, {when}"


@dataclass(frozen=True)
class Play:
    """One line of the play-by-play."""

    id: str
    kind: str
    at: datetime | None  # when it really happened
    period: int | None
    clock: str | None
    team_id: str | None
    points: int  # 0 unless it scored
    score: dict[str, int | None]  # home and away, after the play
    penalty: bool


def _int(value) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _when(value) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else None


def _team(league: str, side: dict) -> Team:
    team = side["team"]
    abbr = team.get("abbreviation", "?")
    abbr = ALIASES.get(abbr, abbr)
    name = TEAMS.get((league, abbr)) or team.get("shortDisplayName") or abbr
    colors = [team[key] for key in ("color", "alternateColor") if team.get(key)]
    return Team(str(team.get("id")), name, _int(side.get("score")), colors)


def _game(league: str, event: dict) -> Game | None:
    competition = event["competitions"][0]
    sides = {side.get("homeAway"): side for side in competition["competitors"]}
    start = _when(event.get("date"))
    if start is None or "home" not in sides or "away" not in sides:
        return None
    status = competition.get("status") or event.get("status") or {}
    last = (competition.get("situation") or {}).get("lastPlay") or {}
    kind = (last.get("type") or {}).get("text") or ""
    penalty = kind == "Penalty" or "PENALTY" in (last.get("text") or "")
    return Game(
        league=league,
        event_id=str(event["id"]),
        state=(status.get("type") or {}).get("state", "pre"),
        start=start,
        away=_team(league, sides["away"]),
        home=_team(league, sides["home"]),
        period=status.get("period"),
        clock=status.get("displayClock"),
        penalty_id=str(last.get("id")) if penalty else None,
    )


def parse_games(league: str, events) -> list[Game]:
    """Read a board, leaving out what cannot be understood."""
    games = []
    for event in events or []:
        try:
            game = _game(league, event)
        except (AttributeError, IndexError, KeyError, TypeError):
            continue
        if game:
            games.append(game)
    return games


def parse_plays(items) -> list[Play]:
    """Read a page of plays."""
    plays = []
    for item in items or []:
        try:
            text = item.get("text") or ""
            team = (item.get("team") or {}).get("$ref") or ""
            plays.append(
                Play(
                    id=str(item["id"]),
                    kind=(item.get("type") or {}).get("text") or "",
                    at=_when(item.get("wallclock")),
                    period=(item.get("period") or {}).get("number"),
                    clock=(item.get("clock") or {}).get("displayValue"),
                    team_id=team.partition("/teams/")[2].partition("?")[0] or None,
                    points=(_int(item.get("scoreValue")) or 1)
                    if item.get("scoringPlay")
                    else 0,
                    score={
                        "home": _int(item.get("homeScore")),
                        "away": _int(item.get("awayScore")),
                    },
                    penalty=bool(item.get("isPenalty")) or "PENALTY" in text,
                )
            )
        except (AttributeError, KeyError, TypeError):
            continue
    return plays


async def _get(session: ClientSession, url: str) -> dict:
    try:
        async with session.get(url, timeout=TIMEOUT) as response:
            response.raise_for_status()
            data = await response.json(content_type=None)
    except (TimeoutError, ClientError, ValueError) as err:
        raise EspnError(str(err) or type(err).__name__) from err
    if not isinstance(data, dict):
        raise EspnError("unexpected answer")
    return data


async def _board(session: ClientSession, league: str, day: str) -> list[Game]:
    url = f"{BASE}/{SPORTS[league]}/{league}/scoreboard?dates={day}"
    return parse_games(league, (await _get(session, url)).get("events"))


async def upcoming(session: ClientSession, now: datetime) -> list[Game]:
    """Return the games on now or in the next day, soonest first."""
    today = now.astimezone(EASTERN)
    # Before dawn, last night's late games may still be on.
    first = -1 if today.hour < 6 else 0
    days = [(today + timedelta(days=n)).strftime("%Y%m%d") for n in range(first, 2)]
    boards = await asyncio.gather(
        *(_board(session, league, day) for league in SPORTS for day in days),
        return_exceptions=True,
    )
    good = [board for board in boards if isinstance(board, list)]
    if not good:
        raise EspnError(f"no board: {boards[0]}")
    games = {
        game.event_id: game
        for board in good
        for game in board
        if game.state == "in"
        or (game.state == "pre" and now - AHEAD / 4 < game.start < now + AHEAD)
    }
    return sorted(games.values(), key=lambda g: (g.state != "in", g.start, g.event_id))


async def follow(
    session: ClientSession, league: str, day: str, event_id: str
) -> Game | None:
    """Return one game as it stands, or None if ESPN no longer has it."""
    for game in await _board(session, league, day):
        if game.event_id == event_id:
            return game
    url = f"{BASE}/{SPORTS[league]}/{league}/scoreboard/{event_id}"
    games = parse_games(league, [await _get(session, url)])
    return games[0] if games else None


class Plays:
    """The end of a game's play-by-play, read page by page."""

    def __init__(self, session: ClientSession, game: Game) -> None:
        self._session = session
        self._url = (
            f"{CORE}/{game.sport}/leagues/{game.league}/events/{game.event_id}"
            f"/competitions/{game.event_id}/plays?limit={PAGE}&page="
        )
        self._page = 1

    async def read(self) -> list[Play]:
        """Return the latest plays, known ones included as they get amended."""
        data = await _get(self._session, f"{self._url}{self._page}")
        plays = parse_plays(data.get("items"))
        last = _int(data.get("pageCount")) or 1
        if last > self._page:
            # The page just read is complete now; the news is on the last one.
            self._page = last
            data = await _get(self._session, f"{self._url}{last}")
            plays += parse_plays(data.get("items"))
        elif self._page > 1 and len(plays) < 5:
            data = await _get(self._session, f"{self._url}{self._page - 1}")
            plays = parse_plays(data.get("items")) + plays
        return plays
