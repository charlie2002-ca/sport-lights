"""Run the integration in a real Home Assistant core with fake bulbs and scores.

python -m pytest tests
"""

import asyncio
import pathlib
import sys
from contextlib import asynccontextmanager
from datetime import timedelta
from types import MappingProxyType

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from aiohttp import ClientSession, web
from homeassistant import loader
from homeassistant.config_entries import ConfigEntries, ConfigEntry
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import category_registry as cr
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity, frame, restore_state, translation
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import label_registry as lr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.sport_lights import colors, effects, espn, lights, manager
from custom_components.sport_lights.const import DOMAIN, EFFECTS, NFL, NHL, TEAMS

IDS = {}


def tid(abbr):
    return IDS.setdefault(abbr, str(len(IDS) + 1))


def event(
    away="BOS",
    home="MTL",
    score=("0", "0"),
    state="in",
    eid="1",
    clock="20:00",
    minutes=-30,
    last=None,
):
    """Build one board event; the score is (away, home)."""
    start = dt_util.utcnow().replace(microsecond=0) + timedelta(minutes=minutes)
    status = {"displayClock": clock, "period": 1, "type": {"state": state}}
    sides = [
        {
            "homeAway": where,
            "score": points,
            "team": {"id": tid(abbr), "abbreviation": abbr, "color": "123456"},
        }
        for where, abbr, points in (("home", home, score[1]), ("away", away, score[0]))
    ]
    competition = {"status": status, "competitors": sides}
    if last:
        competition["situation"] = {"lastPlay": last}
    return {"id": eid, "date": start.isoformat(), "competitions": [competition]}


def play(
    pid, kind="Shot", ago=0, clock="5:00", team=None, points=0, score=(0, 0), **more
):
    """Build one line of the play-by-play that happened ago seconds before."""
    at = dt_util.utcnow() - timedelta(seconds=ago)
    data = {
        "id": str(pid),
        "type": {"text": kind},
        "text": kind,
        "period": {"number": 1},
        "clock": {"displayValue": clock},
        "wallclock": at.isoformat(),
        "scoringPlay": bool(points),
        "scoreValue": points,
        "awayScore": score[0],
        "homeScore": score[1],
        "isPenalty": False,
        **more,
    }
    if team:
        data["team"] = {"$ref": f"http://x/v2/seasons/2027/teams/{tid(team)}?lang=en"}
    return data


class World:
    """A Home Assistant with bulbs that remember what they were told."""

    def __init__(self, hass):
        self.hass = hass
        self.nhl = []
        self.nfl = []
        self.single = None
        self.plays = None  # None: the play-by-play cannot be had
        self.broken = False
        self.requests = 0
        self.calls = []
        self.messages = []

    async def http(self, request):
        self.requests += 1
        path = request.path
        if self.broken:
            return web.Response(status=500)
        if path.startswith("/core/"):
            if self.plays is None:
                return web.Response(status=404)
            size, page = int(request.query["limit"]), int(request.query["page"])
            return web.json_response(
                {
                    "pageCount": max(1, -(-len(self.plays) // size)),
                    "items": self.plays[(page - 1) * size : page * size],
                }
            )
        league = "nhl" if "/hockey/nhl/" in path else "nfl"
        if path.endswith("/scoreboard"):
            day = request.query["dates"]
            events = [
                e
                for e in getattr(self, league)
                if all(g.day == day for g in espn.parse_games(league, [e]))
            ]
            return web.json_response({"events": events})
        if self.single is None:
            return web.Response(status=404)
        return web.json_response(self.single)

    async def service(self, call):
        data = dict(call.data)
        name = f"{call.domain}.{call.service}"
        self.calls.append((name, data))
        ids = data.get("entity_id")
        ids = [ids] if isinstance(ids, str) else ids
        if call.domain == "notify":
            self.messages.append(data["message"])
            return
        for eid in ids:
            old = self.hass.states.get(eid)
            attrs = dict(old.attributes)
            if name == "text.set_value":
                self.hass.states.async_set(eid, data["value"], attrs)
                continue
            if "brightness_pct" in data:
                data["brightness"] = round(data["brightness_pct"] * 2.55)
            for key in ("effect", "rgb_color", "brightness"):
                if key in data:
                    value = data[key]
                    attrs[key] = tuple(value) if isinstance(value, list) else value
            if "rgb_color" in data or name == "light.turn_off":
                attrs["effect"] = "off" if "effect_list" in attrs else None
            state = "off" if name == "light.turn_off" else "on"
            self.hass.states.async_set(eid, state, attrs)

    def eid(self, domain, key):
        entry = self.hass.config_entries.async_entries(DOMAIN)[0]
        return er.async_get(self.hass).async_get_entity_id(
            domain, DOMAIN, f"{entry.entry_id}_{key}"
        )

    def state(self, domain, key):
        return self.hass.states.get(self.eid(domain, key)).state

    async def do(self, domain, service, key, **data):
        await self.hass.services.async_call(
            domain, service, {"entity_id": self.eid(domain, key), **data}, blocking=True
        )

    async def until(self, check, seconds=4):
        async with asyncio.timeout(seconds):
            while not check():
                await asyncio.sleep(0.01)

    def scenes(self):
        return [d["value"] for n, d in self.calls if n == "text.set_value"]

    @property
    def manager(self):
        return self.hass.config_entries.async_entries(DOMAIN)[0].runtime_data


@asynccontextmanager
async def world(tmp_path, monkeypatch, restore=None, setup=None, old=None, **answers):
    """Start a core, add the integration through its form, and clean up."""
    (tmp_path / "custom_components").mkdir()
    (tmp_path / "custom_components" / DOMAIN).symlink_to(
        ROOT / "custom_components" / DOMAIN
    )
    hass = HomeAssistant(str(tmp_path))
    frame.async_setup(hass)
    loader.async_setup(hass)
    translation.async_setup(hass)
    entity.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    dr.async_setup(hass)
    for registry in (dr, ar, fr, lr, cr, er, ir):
        result = registry.async_load(hass)
        if asyncio.iscoroutine(result):
            await result
    await restore_state.async_load(hass)
    for eid, value in (restore or {}).items():
        extra = None
        if eid.startswith("number."):
            from homeassistant.components.number import NumberExtraStoredData

            extra = NumberExtraStoredData(180, 0, 1, "s", float(value))
        restore_state.async_get(hass).last_states_by_entity_id[eid] = (
            restore_state.StoredState(
                State(eid, *value) if isinstance(value, tuple) else State(eid, value),
                extra,
                dt_util.utcnow(),
            )
        )

    w = World(hass)
    app = web.Application()
    app.router.add_get("/{tail:.*}", w.http)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(espn, "BASE", f"http://127.0.0.1:{port}/site")
    monkeypatch.setattr(espn, "CORE", f"http://127.0.0.1:{port}/core")
    session = ClientSession()
    monkeypatch.setattr(manager, "async_get_clientsession", lambda _: session)
    monkeypatch.setattr(manager, "LIVE_POLL", 0.05)
    monkeypatch.setattr(manager, "ERROR_POLL", 0.05)
    monkeypatch.setattr(lights, "FLASH_SECONDS", 0.6)
    monkeypatch.setattr(manager, "SOON_POLL", 0.05)
    monkeypatch.setattr(manager, "PENALTY_SECONDS", {"football": 0.5, "hockey": 0.9})

    for domain in ("light", "text", "button", "number", "select", "switch"):
        assert await async_setup_component(hass, domain, {})
    for domain, name in (
        ("light", "turn_on"),
        ("light", "turn_off"),
        ("text", "set_value"),
        ("notify", "send_message"),
    ):
        hass.services.async_register(domain, name, w.service)

    tuya = ConfigEntry(
        version=1,
        minor_version=1,
        domain="tuya_local",
        title="g",
        data={},
        options={},
        source="user",
        unique_id="g",
        discovery_keys=MappingProxyType({}),
        subentries_data=(),
    )
    hass.config_entries._entries[tuya.entry_id] = tuya
    registry = er.async_get(hass)
    for g in ("g1", "g2"):
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=tuya.entry_id, identifiers={("tuya_local", g)}
        )
        registry.async_get_or_create(
            "light",
            "tuya_local",
            f"{g}l",
            suggested_object_id=g,
            device_id=device.id,
            config_entry=tuya,
        )
        registry.async_get_or_create(
            "text",
            "tuya_local",
            f"{g}t",
            suggested_object_id=f"{g}_scene",
            device_id=device.id,
            config_entry=tuya,
            translation_key="scene",
            disabled_by=er.RegistryEntryDisabler.INTEGRATION,
        )
        hass.states.async_set(
            f"light.{g}",
            "on",
            {
                "effect_list": ["Scene", "Music", "off"],
                "effect": "off",
                "brightness": 90,
                "rgb_color": (9, 8, 7),
                "supported_color_modes": ["rgb"],
                "color_mode": "rgb",
            },
        )
        hass.states.async_set(f"text.{g}_scene", "0c0000")
    hass.states.async_set(
        "light.noma",
        "on",
        {
            "rgb_color": (1, 2, 3),
            "brightness": 50,
            "supported_color_modes": ["rgb"],
            "color_mode": "rgb",
        },
    )
    hass.states.async_set("light.dead", "unavailable")
    hass.states.async_set("light.all", "on", {"entity_id": ["light.g1", "light.g2"]})
    if setup:
        setup(hass)
    await hass.async_start()
    flows = hass.config_entries.flow
    form = await flows.async_init(DOMAIN, context={"source": "user"})
    assert form["type"] == "form", form
    refused = await flows.async_configure(
        form["flow_id"], {"lights": [], "field_goals": False}
    )
    assert refused["errors"] == {"lights": "no_light"}
    data = {
        "lights": ["light.all", "light.noma", "light.dead"],
        "phone": "notify.iphone",
        "field_goals": False,
        **answers,
    }
    done = await flows.async_configure(form["flow_id"], data)
    assert done["type"] == "create_entry", done
    if old:  # answers given to an older version
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        hass.config_entries.async_update_entry(entry, data={**entry.data, **old})
    await hass.async_block_till_done()
    try:
        yield w
    finally:
        await hass.async_stop(force=True)
        await session.close()
        await runner.cleanup()


def run(scenario, tmp_path, monkeypatch, **answers):
    async def go():
        async with world(tmp_path, monkeypatch, **answers) as w:
            await scenario(w)

    asyncio.run(go())


def looks(w):
    keys = ("rgb_color", "brightness", "effect")
    return {
        s.entity_id: (s.state, *(s.attributes.get(k) for k in keys))
        for s in w.hass.states.async_all("light")
        if s.entity_id != "light.all"
    }


def color(w, light):
    return w.hass.states.get(f"light.{light}").attributes["rgb_color"]


def text(w, bulb):
    return w.hass.states.get(f"text.{bulb}_scene").state


def fading(w, bulb):
    return w.hass.states.get(f"light.{bulb}").attributes["effect"] == "Scene"


async def settled(w):
    """Wait until nothing plays any more."""
    await w.until(lambda: not w.manager.lights.lock.locked(), 6)
    await asyncio.sleep(0.05)


async def pick(w, *, delay=0, league="nhl", **kw):
    """Put a game on the board and choose it as a person would."""
    if not getattr(w, league):
        setattr(w, league, [event(**kw)])
    await w.manager._list_games()
    label = w.manager._label(w.manager.games[0])
    await w.do("number", "set_value", "tv_delay", value=delay)
    await w.do("number", "set_value", "margin", value=0)
    await w.do("select", "select_option", "watching", option=label)
    await asyncio.sleep(0.15)
    return label


CODE = effects.CANADIENS_CODE


def test_choosing_a_game(tmp_path, monkeypatch):
    async def scenario(w):
        assert w.state("select", "watching") == "Aucun"
        assert w.state("select", "side") == "Neutre"
        w.nhl = [
            event("TOR", "OTT", state="pre", eid="1", minutes=300),
            event("MTL", "TB", state="pre", eid="2", minutes=200),
            event("PIT", "NYR", state="post", eid="3", minutes=-200),
            event("CHI", "STL", state="pre", eid="4", minutes=60 * 30),
            {"id": "5", "competitions": []},
        ]
        w.nfl = [event("BAL", "CIN", eid="6"), event("NE", "DAL", eid="7")]
        await w.manager._list_games()
        options = w.hass.states.get(w.eid("select", "watching")).attributes["options"]
        names = [option.split(",")[0] for option in options]
        # On now first, then by time; not the finished one nor the day after.
        assert names[0] == "Aucun" and names[3:] == [
            "Canadiens @ Lightning",
            "Maple Leafs @ Senators",
        ]
        assert set(names[1:3]) == {"Ravens @ Bengals", "Patriots @ Cowboys"}
        side = w.eid("select", "side")
        for option in options[1:]:
            await w.do("select", "select_option", "watching", option=option)
            state = w.hass.states.get(side)
            away, home = option.split(",")[0].split(" @ ")
            assert state.attributes["options"] == ["Neutre", away, home]
            liked = {"Canadiens", "Bengals"} & {away, home}
            assert state.state == (liked.pop() if liked else "Neutre")
        await w.do("select", "select_option", "side", option="Senators")
        assert w.manager._mine.name == "Senators"
        assert w.state("sensor", "game").startswith("Commence à")
        await w.do("select", "select_option", "watching", option="Aucun")
        assert w.state("sensor", "game") == "Aucun match choisi"
        await asyncio.sleep(0.2)
        asked = w.requests
        await asyncio.sleep(0.3)
        assert w.requests == asked, "nothing is read when no game is chosen"

    run(scenario, tmp_path, monkeypatch)


def test_goal_from_the_board_alone(tmp_path, monkeypatch):
    async def scenario(w):
        assert er.async_get(w.hass).async_get("text.g1_scene").disabled_by is None
        before = looks(w)
        await pick(w, score=("0", "2"))
        await asyncio.sleep(0.2)
        assert not w.scenes(), "the score so far is not news"
        assert w.state("sensor", "game") == "En cours"
        w.nhl = [event(score=("0", "3"))]
        await w.until(w.scenes)
        await settled(w)
        assert w.scenes() == [CODE]
        rgb = {tuple(d["rgb_color"]) for n, d in w.calls if "rgb_color" in d}
        assert {(0, 0, 255), (255, 255, 255), (0, 0, 0)} <= rgb
        assert not any("light.dead" in str(d["entity_id"]) for _, d in w.calls)
        assert looks(w) == before
        # A refused goal and a feed hiccup are silent, the next real goal is not.
        for score in ("2", "3", "0", "3", None, "3"):
            if score == "3" and len(w.scenes()) == 1:
                w.nhl = [event(score=("0", "3"))]
                await w.until(lambda: len(w.scenes()) == 2)
                await settled(w)
                continue
            w.nhl = [event(score=("0", score))]
            await asyncio.sleep(0.2)
        assert len(w.scenes()) == 2

    run(scenario, tmp_path, monkeypatch)


def test_real_time_keeps_the_light_with_the_tv(tmp_path, monkeypatch):
    async def scenario(w):
        w.plays = [play(1, ago=100)]
        await pick(w, delay=5)
        # It happened 3 s ago: 2 s left, however late the board is.
        w.plays.append(play(2, "Goal", ago=3, team="MTL", points=1, score=(0, 1)))
        began = asyncio.get_running_loop().time()
        await asyncio.sleep(1)
        w.nhl = [event(score=("0", "1"))]
        await w.until(w.scenes)
        assert 1.6 < asyncio.get_running_loop().time() - began < 2.6
        await asyncio.sleep(1.5)
        assert w.scenes() == [CODE], "one goal, one flash"
        # The board first, then the play that says when.
        w.nhl = [event(score=("0", "2"))]
        await w.until(lambda: len(w.manager._goals) == 2)
        w.plays.append(play(3, "Goal", ago=4.5, team="MTL", points=1, score=(0, 2)))
        await w.until(lambda: len(w.scenes()) == 2, 2)
        await asyncio.sleep(1)
        assert len(w.manager._goals) == 2 and w.manager._goals[1].exact

    run(scenario, tmp_path, monkeypatch)


def test_delay_corrected_while_waiting(tmp_path, monkeypatch):
    async def scenario(w):
        w.plays = [play(1, ago=100)]
        await pick(w, delay=60)
        w.plays.append(play(2, "Goal", team="MTL", points=1, score=(0, 1)))
        await w.until(lambda: w.manager._goals)
        await w.do("button", "press", "later")
        assert w.state("number", "tv_delay") == "65"
        for _ in range(14):
            await w.do("button", "press", "sooner")
        assert w.state("number", "tv_delay") == "0"
        await w.until(w.scenes)

    run(scenario, tmp_path, monkeypatch)


def test_joining_midway(tmp_path, monkeypatch):
    async def scenario(w):
        # One goal already shown on TV, one the TV has yet to show.
        w.plays = [play(n, ago=200 - n) for n in range(30)]
        w.plays += [
            play(40, "Goal", ago=50, team="MTL", points=1, score=(0, 1)),
            play(41, "Tripping", ago=40, isPenalty=True),
            play(42, "Goal", ago=9, team="MTL", points=1, score=(0, 2)),
        ]
        await pick(w, delay=10, score=("0", "2"))
        await w.until(w.scenes)
        await asyncio.sleep(1)
        assert w.scenes() == [CODE]

    run(scenario, tmp_path, monkeypatch)


def amber_now(w):
    return all(fading(w, g) and text(w, g)[6:8] == "00" for g in ("g1", "g2")) and (
        color(w, "noma") == effects.AMBER_RGB
    )


def test_penalties(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        w.plays = [play(1, ago=100)]
        await pick(w)
        # Either team, and one light for several penalties on a whistle.
        w.plays += [
            play(2, "Fighting", ago=1, team="BOS", isPenalty=True),
            play(3, "Fighting", ago=1, team="MTL", isPenalty=True),
        ]
        await w.until(lambda: amber_now(w))
        assert "0026" in text(w, "g1")
        await settled(w)
        assert looks(w) == before
        await asyncio.sleep(0.3)
        assert len({c for c in w.scenes()}) == 1 and len(w.manager._penalties) == 1
        # Too late to make sense, or not wanted.
        w.calls.clear()
        w.plays.append(play(4, "Hooking", ago=50, isPenalty=True))
        await asyncio.sleep(0.3)
        await w.do("switch", "turn_off", "penalties")
        w.plays.append(play(5, "Hooking", ago=-20, isPenalty=True))
        await asyncio.sleep(0.3)
        assert not w.calls

    run(scenario, tmp_path, monkeypatch)


def test_flag_added_to_a_known_play_and_goal_over_it(tmp_path, monkeypatch):
    async def scenario(w):
        monkeypatch.setattr(manager, "PENALTY_SECONDS", {"football": 5, "hockey": 5})
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        w.plays = [play(1, "Rush", ago=2)]
        await pick(w, league="nfl", away="BAL", home="CIN")
        await w.until(lambda: fading(w, "g1"))
        during, codes = looks(w), (text(w, "g1"), text(w, "g2"))
        w.plays[0]["text"] = "Rush for 3 yards. PENALTY on BAL, Holding, declined."
        await w.until(lambda: amber_now(w))
        # A touchdown does not wait for the end of the flag.
        w.plays.append(play(2, "Rushing Touchdown", team="CIN", points=6, score=(0, 7)))
        flash = effects.build("Bengals", "Équipe", []).code
        await w.until(lambda: flash in w.scenes(), 2)
        await settled(w)
        assert looks(w) == during and (text(w, "g1"), text(w, "g2")) == codes

    run(scenario, tmp_path, monkeypatch)


def test_flag_from_the_board_alone(tmp_path, monkeypatch):
    async def scenario(w):
        await pick(w, league="nfl", away="BAL", home="CIN")
        last = {"id": "9", "type": {"text": "Punt"}, "text": "Punts. PENALTY on BAL"}
        w.nfl = [event("BAL", "CIN", last=last)]
        await w.until(lambda: amber_now(w))
        await settled(w)
        w.calls.clear()
        await asyncio.sleep(0.3)
        assert not w.calls

    run(scenario, tmp_path, monkeypatch)


def test_football_scores(tmp_path, monkeypatch):
    async def scenario(w):
        await pick(w, league="nfl", away="BAL", home="CIN")
        for score in ("3", "4"):
            w.nfl = [event("BAL", "CIN", ("0", score))]
            await asyncio.sleep(0.2)
        assert not w.scenes()
        w.nfl = [event("BAL", "CIN", ("0", "10"))]
        await w.until(w.scenes)
        await w.until(lambda: len(w.manager._goals) == 1)
        # The extra point, and the play itself, are the same touchdown.
        w.plays = [
            play(
                1,
                "Interception Return Touchdown",
                ago=-5,
                team="BAL",
                points=6,
                score=(0, 11),
            ),
        ]
        w.plays[0]["team"] = {"$ref": f"x/teams/{tid('CIN')}"}
        w.nfl = [event("BAL", "CIN", ("0", "11"))]
        await asyncio.sleep(0.4)
        assert len(w.manager._goals) == 1

    run(scenario, tmp_path, monkeypatch)


def test_field_goals_when_asked(tmp_path, monkeypatch):
    async def scenario(w):
        await pick(w, league="nfl", away="BAL", home="CIN")
        w.nfl = [event("BAL", "CIN", ("0", "3"))]
        await w.until(w.scenes)

    run(scenario, tmp_path, monkeypatch, field_goals=True)


def test_who_scored_when_the_other_team_had_the_ball(tmp_path, monkeypatch):
    async def scenario(w):
        w.plays = [play(1, "Rush", ago=60)]
        await pick(w, league="nfl", away="BAL", home="CIN")
        w.plays.append(
            play(2, "Interception Return Touchdown", team="BAL", points=6, score=(0, 7))
        )
        await w.until(w.scenes)
        assert w.scenes() == [effects.build("Bengals", "Équipe", []).code]

    run(scenario, tmp_path, monkeypatch)


def test_opponent_and_neutral(tmp_path, monkeypatch):
    async def scenario(w):
        await pick(w)
        w.nhl = [event(score=("1", "0"))]
        await asyncio.sleep(0.3)
        assert not w.scenes()
        await w.do("switch", "turn_on", "opponent")
        await asyncio.sleep(0.2)
        assert not w.scenes(), "turning it on does not replay an old goal"
        bruins = effects.build("Bruins", "Équipe", []).code
        w.nhl = [event(score=("2", "0"))]
        await w.until(w.scenes)
        assert w.scenes() == [bruins]
        # Neutral: everyone's goals, whatever the switch says.
        await w.do("switch", "turn_off", "opponent")
        await w.do("select", "select_option", "side", option="Neutre")
        w.nhl = [event(score=("3", "0"))]
        await w.until(lambda: len(w.scenes()) == 2)
        w.nhl = [event(score=("3", "1"))]
        await w.until(lambda: len(w.scenes()) == 3)
        assert w.scenes() == [bruins, bruins, CODE]

    run(scenario, tmp_path, monkeypatch)


def test_changing_game_during_the_wait_cancels(tmp_path, monkeypatch):
    async def scenario(w):
        w.plays = [play(1, ago=100)]
        await pick(w, delay=1)
        w.plays.append(play(2, "Goal", team="MTL", points=1, score=(0, 1)))
        await w.until(lambda: w.manager._goals)
        await w.do("select", "select_option", "watching", option="Aucun")
        await asyncio.sleep(1.3)
        assert not w.scenes()

    run(scenario, tmp_path, monkeypatch)


def test_overtime_winner_then_everything_is_put_away(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await pick(w, score=("2", "2"))
        await w.until(lambda: fading(w, "g1"))
        w.nhl = [event(score=("2", "3"), state="post")]
        await w.until(lambda: CODE in w.scenes())
        assert w.state("select", "watching") != "Aucun", "not before the TV shows it"
        assert w.state("sensor", "game") == "Terminé"
        await w.until(lambda: w.state("select", "watching") == "Aucun", 6)
        await settled(w)
        assert looks(w) == before and w.manager._timer is None

    run(scenario, tmp_path, monkeypatch)


def test_board_losing_the_game_is_made_up_for(tmp_path, monkeypatch):
    async def scenario(w):
        await pick(w, score=("0", "2"))
        w.single, w.nhl = event(score=("0", "2")), []
        await asyncio.sleep(0.2)
        assert w.state("sensor", "game") == "En cours"
        w.single = event(score=("0", "3"))
        await w.until(w.scenes)

    run(scenario, tmp_path, monkeypatch)


def test_outage_and_long_sleep(tmp_path, monkeypatch):
    async def scenario(w):
        await pick(w, score=("0", "1"))
        monkeypatch.setattr(manager, "LIVE_POLL", 0.02)
        w.broken = True
        await w.until(lambda: "inaccessible" in w.state("sensor", "game"))
        w.nhl = [event(score=("0", "2"))]
        w.broken = False
        await w.until(w.scenes)
        await settled(w)
        # Hours later, goals missed while asleep are no news.
        w.manager._read_at -= timedelta(hours=1)
        w.nhl = [event(score=("0", "5"))]
        await asyncio.sleep(0.4)
        assert len(w.scenes()) == 1
        w.nhl = [event(score=("0", "6"))]
        await w.until(lambda: len(w.scenes()) == 2)

    run(scenario, tmp_path, monkeypatch)


def test_utah_under_both_its_names(tmp_path, monkeypatch):
    async def scenario(w):
        for abbr in ("UTA", "UTAH"):
            game = espn.parse_games("nhl", [event(abbr, "MTL")])[0]
            assert game.away.name == "Mammoth"

    run(scenario, tmp_path, monkeypatch)


def test_buttons_and_every_mood(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        for mood in EFFECTS:
            await w.do("select", "select_option", "effect", option=mood)
            await w.do("button", "press", "test")
            assert looks(w) == before
        assert len(set(w.scenes())) == 4
        assert w.messages == ["Canadiens : 3 ampoule(s)."] * 4
        await w.do("button", "press", "test_penalty")
        assert effects.amber(353) in w.scenes() and looks(w) == before
        for light in ("g1", "g2", "noma"):
            w.hass.states.async_set(f"light.{light}", "unavailable")
        await w.do("button", "press", "test")
        assert w.messages[-1] == "Aucune lumière disponible."

    run(scenario, tmp_path, monkeypatch)


def test_bulb_already_playing_its_own_scene(tmp_path, monkeypatch):
    async def scenario(w):
        s = w.hass.states.get("light.g1")
        w.hass.states.async_set("light.g1", "on", {**s.attributes, "effect": "Scene"})
        for button in ("test", "test_penalty"):
            await w.do("button", "press", button)
            assert text(w, "g1") == "0c0000"
            assert fading(w, "g1") and not fading(w, "g2")

    run(scenario, tmp_path, monkeypatch)


def test_calibration_on_a_play(tmp_path, monkeypatch):
    async def scenario(w):
        await w.do("button", "press", "calibrate")
        assert "attends qu'il commence" in w.messages[-1]
        w.plays = [play(1, ago=100)]
        await pick(w, delay=30)
        await w.do("button", "press", "calibrate")
        # A face-off shows a clock that has been standing still: not a mark.
        w.plays.append(play(2, "Face Off", clock="6:22"))
        w.plays.append(play(3, "Shot", clock="6:22"))
        await asyncio.sleep(0.3)
        assert "Pèse" not in w.messages[-1]
        w.plays.append(play(4, "Shot", ago=2, clock="6:30"))
        await w.until(lambda: "Pèse encore" in w.messages[-1])
        assert "13:30 (période 1)" in w.messages[-1], "the TV counts down"
        await asyncio.sleep(1)
        await w.do("button", "press", "calibrate")
        await w.until(lambda: "réglé" in w.messages[-1])
        assert w.state("number", "tv_delay") == "3"
        assert int(w.state("sensor", "lag")) in (0, 1, 2)

    run(scenario, tmp_path, monkeypatch)


def test_calibration_on_the_clock_alone(tmp_path, monkeypatch):
    async def scenario(w):
        monkeypatch.setattr(manager, "CLOCK_FALLBACK", 0.2)
        await pick(w, league="nfl", away="BAL", home="CIN")
        await w.do("button", "press", "calibrate")
        await asyncio.sleep(0.4)
        w.nfl = [event("BAL", "CIN", clock="7:45")]
        await w.until(lambda: w.messages and "affiche 7:45" in w.messages[-1])
        await w.do("button", "press", "calibrate")
        await w.until(lambda: "réglé" in w.messages[-1])
        assert w.state("number", "tv_delay") == "15"

    run(scenario, tmp_path, monkeypatch)


def test_calibration_football_words(tmp_path, monkeypatch):
    async def scenario(w):
        w.plays = [play(1, ago=100)]
        await pick(w, league="nfl", away="BAL", home="CIN")
        await w.do("button", "press", "calibrate")
        w.plays.append(play(2, "Rush", clock="2:52"))
        await w.until(lambda: w.messages and "part à 2:52" in w.messages[-1])

    run(scenario, tmp_path, monkeypatch)


HABS = (
    "0c0a0a0200f003e801f4000000000a0a0200000000000001f403e80a0a02000003e801f400000000"
)


def test_ambience_from_choice_to_end(tmp_path, monkeypatch):
    async def scenario(w):
        old = w.hass.states.get("light.g1")
        w.hass.states.async_set("light.g1", "on", {**old.attributes, "effect": "Scene"})
        old = w.hass.states.get("light.noma")
        w.hass.states.async_set("light.noma", "off", old.attributes)
        before = looks(w)
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await asyncio.sleep(0.2)
        assert looks(w) == before, "nothing without a game"

        # On well before the game starts.
        await pick(w, state="pre", minutes=120)
        await w.until(lambda: color(w, "noma") == (255, 0, 0) and fading(w, "g2"))
        assert text(w, "g1") == text(w, "g2") == HABS
        assert w.hass.states.get("light.noma").state == "on"
        await w.do("number", "set_value", "fade_speed", value=3)
        await w.until(lambda: text(w, "g2") == HABS.replace("0a0a02", "030302"))

        await w.do("select", "select_option", "ambience", option="Les deux équipes")
        await w.until(lambda: "0029" in text(w, "g2"))
        assert "00f0" in text(w, "g1") and color(w, "noma") == (255, 0, 0)
        # Changing sides swaps the lamps.
        await w.do("select", "select_option", "side", option="Bruins")
        await w.until(lambda: "0029" in text(w, "g1") and "00f0" in text(w, "g2"))

        await w.do("select", "select_option", "watching", option="Aucun")
        await w.until(lambda: w.manager.lights.ambient is None)
        await settled(w)
        after = looks(w)
        assert after["light.g2"] == before["light.g2"]
        assert after["light.g1"] == before["light.g1"] and text(w, "g1") == "0c0000"
        # An unlit bulb has no colour to give back.
        assert after["light.noma"][0] == "off"

    run(scenario, tmp_path, monkeypatch)


def test_ambience_places_teams_and_dominant_colours(tmp_path, monkeypatch):
    async def scenario(w):
        w.manager.lights.roles.clear()
        await w.do("select", "select_option", "ambience", option="Les deux équipes")
        await pick(w)
        await w.until(lambda: fading(w, "g1") and color(w, "dead") != (5, 5, 5))
        await asyncio.sleep(0.2)
        assert "0029" in text(w, "g2") and "00f0" in text(w, "g1")
        assert color(w, "noma") == (255, 0, 0) and color(w, "dead") == (0, 0, 255)
        assert color(w, "extra")[0] == 255 and color(w, "extra")[2] < 40

    def bulbs(hass):
        for light in ("dead", "extra"):
            hass.states.async_set(f"light.{light}", "on", {"rgb_color": (5, 5, 5)})

    run(
        scenario,
        tmp_path,
        monkeypatch,
        setup=bulbs,
        old={"opponent_lights": ["light.g2", "light.extra"]},
    )


def test_one_globe_and_one_noma_show_both_teams(tmp_path, monkeypatch):
    async def scenario(w):
        await pick(w, away="BOS", home="TOR")  # neutral: both teams
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await w.until(lambda: fading(w, "g1") and color(w, "noma") != (1, 2, 3))
        assert "0029" in text(w, "g1") and color(w, "noma")[2] == 255

    run(scenario, tmp_path, monkeypatch, lights=["light.noma", "light.g1"])


async def give(w, light, role):
    entity = w.eid("select", f"lamp_light.{light}")
    await w.hass.services.async_call(
        "select", "select_option", {"entity_id": entity, "option": role}, blocking=True
    )


def test_a_colour_for_each_lamp(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        entity = w.hass.states.get(w.eid("select", "lamp_light.noma"))
        assert entity.state == "Automatique"
        assert not any("fondu" in option for option in entity.attributes["options"])
        globe = w.hass.states.get(w.eid("select", "lamp_light.g1"))
        assert "Adversaire : fondu" in globe.attributes["options"]

        # Without a game, the lamp shows its new colour at once.
        await give(w, "noma", "Mon équipe : couleur 2")
        await w.until(lambda: color(w, "noma") == (0, 0, 255))
        await give(w, "g1", "Adversaire : fondu")
        await w.until(lambda: "0029" in text(w, "g1") and fading(w, "g1"))
        await give(w, "g2", "Pas d'ambiance")
        await w.until(lambda: looks(w)["light.g2"] == before["light.g2"])
        assert fading(w, "g1") and color(w, "noma") == (0, 0, 255)
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: w.manager.lights.ambient is None)
        await settled(w)
        assert looks(w) == before

        # During a game, for whichever teams play.
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await pick(w, away="BUF", home="MTL")
        await w.until(lambda: fading(w, "g1") and color(w, "noma") == (0, 0, 255))
        assert "00e6" in text(w, "g1") and looks(w)["light.g2"] == before["light.g2"]
        w.calls.clear()
        await give(w, "noma", "Blanc")
        await w.until(lambda: color(w, "noma") == (255, 255, 255))
        assert not w.scenes(), "the other lamps are left alone"
        # A bulb with a scene engine can hold one colour too.
        await give(w, "g1", "Mon équipe : couleur 1")
        await w.until(lambda: color(w, "g1") == (255, 0, 0) and not fading(w, "g1"))
        assert w.hass.states.get("light.g1").attributes["brightness"] == 127
        during = looks(w)
        w.nhl = [event("BUF", "MTL", ("0", "1"))]
        await w.until(lambda: CODE in w.scenes())
        await settled(w)
        assert looks(w) == during

        # Kept after a reload.
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        await w.hass.config_entries.async_reload(entry.entry_id)
        await w.until(lambda: color(w, "noma") == (255, 255, 255))
        assert w.state("select", "lamp_light.g1") == "Mon équipe : couleur 1"
        await w.do("select", "select_option", "watching", option="Aucun")
        await w.until(lambda: w.manager.lights.ambient is None)
        await settled(w)
        assert looks(w) == before

    run(scenario, tmp_path, monkeypatch)


def test_dimming(tmp_path, monkeypatch):
    def level(w, bulb):
        code = text(w, bulb)
        return int(code[2:][14:18], 16) / 10

    def slide(w, bulb, brightness, **more):
        """Move a lamp's own dimmer, as Tuya Local reports it."""
        state = w.hass.states.get(f"light.{bulb}")
        attributes = {**state.attributes, "brightness": brightness, **more}
        w.hass.states.async_set(f"light.{bulb}", "on", attributes)

    async def scenario(w):
        monkeypatch.setattr(lights, "SETTLE", 0.05)
        before = looks(w)
        # Seen at once without a game.
        await w.do("number", "set_value", "intensity", value=20)
        await w.until(
            lambda: fading(w, "g1") and level(w, "g1") == level(w, "g2") == 20
        )
        assert w.hass.states.get("light.noma").attributes["brightness"] == 51
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: w.manager.lights.ambient is None)
        await settled(w)
        assert looks(w) == before

        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await pick(w)
        await w.until(lambda: fading(w, "g1") and level(w, "g1") == 20)
        await settled(w)
        # One lamp on its own; the others stay as they are.
        slide(w, "g1", 204)
        await w.until(lambda: level(w, "g1") == 80)
        slide(w, "noma", 26)
        await asyncio.sleep(0.2)
        assert level(w, "g2") == 20 and fading(w, "g1")
        assert w.hass.states.get("light.noma").attributes["brightness"] == 26
        # Kept through a penalty, a goal and another colour.
        await w.do("button", "press", "test_penalty")
        assert effects.amber(800) in w.scenes() and effects.amber(200) in w.scenes()
        w.nhl = [event(score=("0", "1"))]
        await w.until(lambda: CODE in w.scenes())
        await settled(w)
        await give(w, "noma", "Mon équipe : couleur 2")
        await w.until(lambda: color(w, "noma") == (0, 0, 255))
        assert level(w, "g1") == 80 and level(w, "g2") == 20
        assert w.hass.states.get("light.noma").attributes["brightness"] == 26
        # Another colour picked by hand is not a dimmer.
        slide(w, "g2", 200, hs_color=(120, 100), effect="off")
        await asyncio.sleep(0.2)
        assert not fading(w, "g2")
        # The common one wins again.
        await w.do("number", "set_value", "intensity", value=60)
        await w.until(lambda: level(w, "g1") == level(w, "g2") == 60)
        assert w.hass.states.get("light.noma").attributes["brightness"] == 153

        await w.do("select", "select_option", "watching", option="Aucun")
        await w.until(lambda: w.manager.lights.ambient is None)
        await settled(w)
        after = looks(w)
        assert {k: v for k, v in after.items() if k != "light.g2"} == {
            k: v for k, v in before.items() if k != "light.g2"
        }

        # Softer flashes, same colours.
        w.calls.clear()
        await w.do("number", "set_value", "flash_intensity", value=30)
        await w.do("button", "press", "test")
        soft = w.scenes()[0]
        assert soft == effects.dim(CODE, 30) and len(soft) == len(CODE)
        assert "012c" in soft and "03e803e8" not in soft
        assert {d.get("brightness_pct") for n, d in w.calls if "rgb_color" in d} <= {
            30,
            None,
        }

    run(scenario, tmp_path, monkeypatch)


def test_margin(tmp_path, monkeypatch):
    async def scenario(w):
        assert w.state("number", "margin") == "5"
        w.plays = [play(1, ago=100)]
        await pick(w, delay=1)
        await w.do("number", "set_value", "margin", value=2)
        w.plays.append(play(2, "Goal", team="MTL", points=1, score=(0, 1)))
        began = asyncio.get_running_loop().time()
        await w.until(w.scenes)
        assert 2.6 < asyncio.get_running_loop().time() - began < 3.5

    run(scenario, tmp_path, monkeypatch)


def test_team_colours_changed_on_the_page(tmp_path, monkeypatch):
    async def scenario(w):
        def shown():
            return [w.state("select", f"color_{n}") for n in (1, 2, 3)]

        async def choose(place, name):
            await w.do("select", "select_option", f"color_{place}", option=name)

        before = looks(w)
        assert w.state("select", "edited_team") == "Canadiens"
        assert shown() == ["Rouge", "Bleu", "Blanc"]
        # Shown at once without a game, then the lamps go back.
        await w.do("select", "select_option", "edited_team", option="Steelers")
        assert shown() == ["Or", "Blanc", "Aucune"]
        await choose(1, "Mauve")
        await w.until(lambda: color(w, "noma") == (128, 0, 255) and fading(w, "g1"))
        assert "010e" in text(w, "g1")
        await choose(3, "Vert")
        assert shown() == ["Mauve", "Blanc", "Vert"]
        await choose(2, "Aucune")
        assert shown() == ["Mauve", "Vert", "Aucune"]
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: w.manager.lights.ambient is None)
        await settled(w)
        assert looks(w) == before

        # Used in a game, flash and ambience, once restarted too.
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        await w.hass.config_entries.async_reload(entry.entry_id)
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await pick(w, league="nfl", away="PIT", home="CLE")
        await w.do("select", "select_option", "side", option="Steelers")
        assert w.state("select", "edited_team") == "Steelers"
        assert shown() == ["Mauve", "Vert", "Aucune"]
        await w.until(lambda: color(w, "noma") == (128, 0, 255))
        w.calls.clear()
        w.nfl = [event("PIT", "CLE", ("7", "0"))]
        await w.until(lambda: any("010e" in c and c[6:8] == "01" for c in w.scenes()))
        await settled(w)
        await w.do("button", "press", "reset_colors")
        assert shown() == ["Or", "Blanc", "Aucune"]
        await w.until(lambda: color(w, "noma")[0] == 255)

    run(scenario, tmp_path, monkeypatch)


def test_lamps_removed_from_the_form_lose_their_list(tmp_path, monkeypatch):
    async def scenario(w):
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        w.manager.lights.roles.clear()  # no list per lamp before that version
        assert w.manager.lights.role("light.g1") == "Adversaire : fondu"
        assert w.manager.lights.role("light.noma") == "Automatique"
        form = await w.hass.config_entries.options.async_init(entry.entry_id)
        shown = form["data_schema"]({"field_goals": False})["lights"]
        assert shown == ["light.noma", "light.g1"], "both old lists are kept"
        await w.hass.config_entries.options.async_configure(
            form["flow_id"], {"lights": ["light.noma"], "field_goals": False}
        )
        await w.hass.async_block_till_done()
        assert w.eid("select", "lamp_light.g1") is None
        assert w.eid("select", "lamp_light.noma")

    run(
        scenario,
        tmp_path,
        monkeypatch,
        old={"lights": ["light.noma"], "opponent_lights": ["light.g1"]},
    )


def test_ambience_and_lights_changed_by_hand(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await pick(w)
        await w.until(lambda: color(w, "noma") == (255, 0, 0))
        # A bulb that comes back late joins in.
        w.hass.states.async_set("light.dead", "on", {"rgb_color": (5, 5, 5)})
        await w.until(lambda: color(w, "dead") == (0, 0, 255))
        noma = w.hass.states.get("light.noma")
        w.hass.states.async_set("light.noma", "off", noma.attributes)
        await asyncio.sleep(0.3)
        assert w.hass.states.get("light.noma").state == "off"
        await w.do("select", "select_option", "ambience", option="Aucune")
        await w.until(lambda: w.manager.lights.ambient is None)
        await settled(w)
        assert w.hass.states.get("light.noma").state == "off"
        assert looks(w)["light.g1"] == before["light.g1"]

    run(scenario, tmp_path, monkeypatch)


def test_ambience_button(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: fading(w, "g1") and "Pèse encore" in w.messages[-1])
        await w.do("number", "set_value", "fade_speed", value=2)
        await w.until(lambda: text(w, "g1").startswith("0c020202"))
        fade = text(w, "g1")
        await w.do("button", "press", "test")
        assert CODE in w.scenes() and fading(w, "g1") and text(w, "g1") == fade
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: w.manager.lights.ambient is None)
        await settled(w)
        assert looks(w) == before
        monkeypatch.setattr(manager, "PREVIEW_SECONDS", 0.2)
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: fading(w, "g1"))
        await w.until(lambda: w.manager.lights.ambient is None)
        await settled(w)
        assert looks(w) == before
        # During a game without ambience, reading the score does not cut it.
        monkeypatch.setattr(manager, "PREVIEW_SECONDS", 30)
        await pick(w)
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: fading(w, "g1"))
        await asyncio.sleep(0.4)
        assert fading(w, "g1")

    run(scenario, tmp_path, monkeypatch)


def test_reload_restart_and_crash(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        label = await pick(w)
        await w.do("select", "select_option", "side", option="Bruins")
        await w.until(lambda: "0029" in text(w, "g1"))
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        assert len((await w.manager.lights._store.async_load())["states"]) == 3

        # A new start with the bulbs still coloured, as after a power cut.
        fresh = manager.SportLights(w.hass, entry)
        await fresh.lights.load()
        fresh.start(w.hass)
        await w.until(lambda: fresh.lights.ambient is None)
        await w.until(lambda: not fresh.lights.lock.locked())
        assert looks(w) == before
        await fresh.stop()
        w.manager.lights.ambient = None

        # A reload finds the same game, side and ambience, and goals still count.
        await w.hass.config_entries.async_reload(entry.entry_id)
        await w.until(lambda: w.state("select", "watching") == label)
        assert w.state("select", "side") == "Bruins"
        await w.until(lambda: fading(w, "g1") and "0029" in text(w, "g1"))
        w.nhl = [event(score=("1", "0"))]
        bruins = effects.build("Bruins", "Équipe", []).code
        await w.until(lambda: bruins in w.scenes())
        await settled(w)
        await w.hass.config_entries.async_unload(entry.entry_id)
        assert looks(w) == before

    run(scenario, tmp_path, monkeypatch)


def test_reload_during_a_flash_restores(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        await pick(w)
        w.nhl = [event(score=("0", "1"))]
        await w.until(w.scenes)
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        await w.hass.config_entries.async_reload(entry.entry_id)
        await asyncio.sleep(1.3)
        assert looks(w) == before

    run(scenario, tmp_path, monkeypatch)


def test_choices_survive_a_restart(tmp_path, monkeypatch):
    async def scenario(w):
        assert w.state("select", "watching") == "Vieux match, lun. 19 h 00"
        assert w.state("select", "effect") == "Party"
        assert w.state("number", "tv_delay") == "33"
        assert w.state("switch", "opponent") == "on"
        assert w.state("switch", "penalties") == "off"
        # The game is long gone: once ESPN says so, nothing is chosen.
        w.single = {"id": "77"}
        monkeypatch.setattr(manager, "ERROR_POLL", 0.05)
        await w.manager.poll()
        assert w.state("select", "watching") == "Aucun"

    old = {"league": "nhl", "event_id": "77", "day": "20261201", "side": "Bruins"}
    run(
        scenario,
        tmp_path,
        monkeypatch,
        restore={
            "select.sport_lights_game": ("Vieux match, lun. 19 h 00", old),
            "select.sport_lights_effect": "Party",
            "number.sport_lights_tv_delay": "33",
            "switch.sport_lights_opponent_effects": "on",
            "switch.sport_lights_amber_on_penalties": "off",
        },
    )


def test_options_and_removal(tmp_path, monkeypatch):
    async def scenario(w):
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        form = await w.hass.config_entries.options.async_init(entry.entry_id)
        await w.hass.config_entries.options.async_configure(
            form["flow_id"], {"lights": ["light.noma"], "field_goals": False}
        )
        await w.hass.async_block_till_done()
        await w.do("button", "press", "test")
        assert not w.messages and not w.scenes(), "phone and other lamps cleared"
        await pick(w)
        await w.hass.config_entries.async_remove(entry.entry_id)
        asked = w.requests
        await asyncio.sleep(0.3)
        assert w.requests == asked

    run(scenario, tmp_path, monkeypatch)


def test_upgrade_drops_the_old_controls(tmp_path, monkeypatch):
    async def scenario(w):
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        registry = er.async_get(w.hass)
        for domain, key in (("select", "team"), ("number", "delay")):
            registry.async_get_or_create(
                domain, DOMAIN, f"{entry.entry_id}_{key}", config_entry=entry
            )
        await w.hass.config_entries.async_reload(entry.entry_id)
        assert w.eid("select", "team") is None and w.eid("number", "delay") is None
        assert w.eid("select", "watching") and w.eid("number", "tv_delay")

    run(scenario, tmp_path, monkeypatch)


def test_a_failing_bulb_does_not_spoil_the_rest(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        service = w.service

        async def broken(call):
            if "light.noma" in call.data["entity_id"]:
                raise RuntimeError("bulb integration bug")
            await service(call)

        w.hass.services.async_register("light", "turn_on", broken)
        await w.do("button", "press", "test")
        assert CODE in w.scenes() and looks(w)["light.g1"] == before["light.g1"]
        await w.do("button", "press", "test_penalty")

    run(scenario, tmp_path, monkeypatch)


def test_effect_codes():
    slow = "0c46460100f003e803e80000000046460100000000000003e803e8464601000003e803e800000000"
    pal = effects.team_colors("Canadiens", [])
    assert "0c" + "".join(effects._unit(c, 70, False) for c in pal) == slow
    for team in TEAMS.values():
        for mood in EFFECTS:
            for reported in ([], ["000000"], ["002d62", "c8102e"], ["bad"]):
                effect = effects.build(team, mood, reported)
                assert (len(effect.code) - 2) % 26 == 0
                assert effect.colors
                assert (len(effect.code) - 2) // 26 <= 8


def test_ambience_colours():
    for team in TEAMS.values():
        for reported in ([], ["000000"], ["002d62", "c8102e"], ["bad"]):
            palette = list(effects.look(team, reported).palette)
            assert effects.DARK not in palette
            assert 1 <= len(effects.look(team, reported).shades) <= 3
            code = effects.fade(palette, 1, 5000)
            assert (len(code) - 2) % 26 == 0 and len(code) <= 210
    bengals = effects.look("Bengals", []).shades
    assert effects.to_rgb(bengals[0])[0] == 255 and bengals[1] == effects.WHITE


def test_every_team_has_its_colours():
    for team in TEAMS.values():
        palette = effects.look(team, []).palette
        if team in ("Kings", "Raiders"):  # black and silver
            assert palette == (effects.WHITE,)
            continue
        first, second = effects.look(team, []).shades[:2]
        assert first != second and first != effects.WHITE, team
        hues = [color[0] for color in palette if color != effects.WHITE]
        assert len(hues) == 1 or colors.hue_gap(*hues) >= 20, team
        assert len({colors.name_of(c) for c in palette}) == len(palette), team
    # A team we do not know uses what ESPN says, twins and black left out.
    assert len(effects.look("?", ["2f95dd", "4b92db"]).palette) == 2
    assert len(effects.look("?", ["04407f", "c60c30"]).palette) == 3
    assert effects.look("?", ["000000"]).palette == (effects.WHITE,)
    for name, pick in colors.PICKS.items():
        assert colors.name_of(pick) == name


def test_long_play_by_play_is_read_to_its_end(tmp_path, monkeypatch):
    async def scenario(w):
        w.plays = [play(n, ago=500 - n) for n in range(24)]
        game = espn.parse_games("nhl", [event()])[0]
        reader = espn.Plays(manager.async_get_clientsession(None), game)
        assert len(await reader.read()) == 24
        # The page turns between two readings: nothing falls in the crack.
        w.plays += [play(n) for n in range(24, 27)]
        assert {p.id for p in await reader.read()} == {str(n) for n in range(27)}
        assert {"24", "25", "26"} <= {p.id for p in await reader.read()}
        w.plays += [play(n) for n in range(27, 120)]
        assert (await reader.read())[-1].id == "119"

    run(scenario, tmp_path, monkeypatch)


def test_parser():
    assert len(NHL) == 32 and len(NFL) == 32 and len(TEAMS) == 64
    assert espn.parse_games("nhl", None) == []
    assert espn.parse_games("nhl", ["?", {}, {"id": 1, "competitions": [{}]}]) == []
    assert espn.parse_plays(["?", {}, None]) == []
    bare = espn.parse_plays([{"id": 1}])[0]
    assert bare.at is None and not bare.penalty and not bare.points
