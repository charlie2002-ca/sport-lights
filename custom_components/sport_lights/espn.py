"""Read one team's game from ESPN's public scoreboard."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from aiohttp import ClientError, ClientSession, ClientTimeout

BASE = "https://site.api.espn.com/apis/site/v2/sports"
TIMEOUT = ClientTimeout(total=10)


class EspnError(Exception):
    """ESPN could not be read."""


@dataclass(frozen=True)
class Opponent:
    """The other side of the game."""

    abbr: str
    name: str
    score: int | None
    colors: list[str]


@dataclass(frozen=True)
class Game:
    """The parts of a game that matter here."""

    event_id: str
    state: str  # pre, in, post
    start: datetime | None
    score: int | None
    period: int | None
    clock: str | None
    opponent: Opponent | None = None


@dataclass(frozen=True)
class Snapshot:
    """A team's game, if any, and its colours."""

    game: Game | None = None
    colors: list[str] = field(default_factory=list)


def _score(value) -> int | None:
    if isinstance(value, dict):  # the team endpoint nests it
        value = value.get("value", value.get("displayValue"))
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _colors(team: dict) -> list[str]:
    return [team[key] for key in ("color", "alternateColor") if team.get(key)]


def _opponent(sides: list, own: dict) -> Opponent | None:
    for side in sides:
        team = side.get("team") or {}
        if side is not own and team.get("abbreviation"):
            abbr = team["abbreviation"]
            name = team.get("shortDisplayName") or team.get("displayName") or abbr
            return Opponent(abbr, name, _score(side.get("score")), _colors(team))
    return None


def parse_events(events, abbr: str) -> Snapshot:
    """Pick the team's game: the live one first, then the next, then the last."""
    try:
        return _parse(events, abbr)
    except (AttributeError, TypeError, ValueError) as err:
        raise EspnError(f"unexpected answer: {err}") from err


def _parse(events, abbr: str) -> Snapshot:
    found = []
    for event in events or []:
        for competition in event.get("competitions") or []:
            sides = competition.get("competitors") or []
            for side in sides:
                team = side.get("team") or {}
                if team.get("abbreviation") != abbr:
                    continue
                status = competition.get("status") or event.get("status") or {}
                try:
                    start = datetime.fromisoformat(
                        str(event.get("date") or competition.get("date"))
                    )
                except ValueError:
                    start = None
                game = Game(
                    event_id=str(event.get("id")),
                    state=(status.get("type") or {}).get("state", "pre"),
                    start=start,
                    score=_score(side.get("score")),
                    period=status.get("period"),
                    clock=status.get("displayClock"),
                    opponent=_opponent(sides, side),
                )
                found.append(Snapshot(game, _colors(team)))
    order = {"in": 0, "pre": 1, "post": 2}
    found.sort(
        key=lambda s: (
            order.get(s.game.state, 3),
            s.game.start.timestamp() if s.game.start else 0,
        )
    )
    return found[0] if found else Snapshot()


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


async def fetch(
    session: ClientSession,
    sport: str,
    league: str,
    abbr: str,
    live_event: str | None = None,
) -> Snapshot:
    """Return the team's current or next game.

    live_event is the game being followed: its final score is still wanted when
    it has just ended, since an overtime goal ends the game.
    """
    root = f"{BASE}/{sport}/{league}"
    data = await _get(session, f"{root}/scoreboard")
    snapshot = parse_events(data.get("events"), abbr)
    if snapshot.game is not None and (
        snapshot.game.state != "post" or snapshot.game.event_id == live_event
    ):
        return snapshot
    # Not on today's board: the team page knows the next game and the colours.
    try:
        team = (await _get(session, f"{root}/teams/{abbr.lower()}")).get("team") or {}
    except EspnError:
        if snapshot.game is not None:
            return snapshot
        raise
    upcoming = parse_events(team.get("nextEvent"), abbr)
    colors = snapshot.colors or upcoming.colors or _colors(team)
    game = upcoming.game if upcoming.game else snapshot.game
    return Snapshot(game, colors)
