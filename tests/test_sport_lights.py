"""Run the integration in a real Home Assistant core with fake bulbs and scores.

python -m pytest tests
"""

import asyncio
import copy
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

from custom_components.sport_lights import effects, espn, manager
from custom_components.sport_lights.const import DOMAIN, EFFECTS, NFL, NHL, TEAMS


def event(
    abbr,
    score="0",
    state="in",
    eid="1",
    clock="20:00",
    hours=0,
    color="0033a0",
    other=("XXX", "9", "00ff00"),
):
    """Build one scoreboard event."""
    start = dt_util.utcnow() + timedelta(hours=hours)
    status = {"displayClock": clock, "period": 1, "type": {"state": state}}
    return {
        "id": eid,
        "date": start.strftime("%Y-%m-%dT%H:%MZ"),
        "status": status,
        "competitions": [
            {
                "status": status,
                "competitors": [
                    {"score": score, "team": {"abbreviation": abbr, "color": color}},
                    {
                        "score": other[1],
                        "team": {"abbreviation": other[0], "color": other[2]},
                    },
                ],
            }
        ],
    }


class World:
    """A Home Assistant with bulbs that remember what they were told."""

    def __init__(self, hass):
        self.hass = hass
        self.events = []
        self.next = None
        self.broken = False
        self.single = None
        self.requests = 0
        self.calls = []
        self.messages = []

    async def http(self, request):
        self.requests += 1
        if self.broken:
            return web.Response(status=500)
        if request.path.endswith("/scoreboard"):
            return web.json_response({"events": self.events})
        if "/scoreboard/" in request.path:
            if self.single is None:
                return web.Response(status=404)
            return web.json_response(self.single)
        abbr = request.path.rsplit("/", 1)[1].upper()
        nxt = [self.next] if self.next else []
        return web.json_response(
            {"team": {"abbreviation": abbr, "color": "ff0000", "nextEvent": nxt}}
        )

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
async def world(tmp_path, monkeypatch, restore=None, setup=None, **answers):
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
            restore_state.StoredState(State(eid, value), extra, dt_util.utcnow())
        )

    w = World(hass)
    app = web.Application()
    app.router.add_get("/{tail:.*}", w.http)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(espn, "BASE", f"http://127.0.0.1:{port}")
    session = ClientSession()
    monkeypatch.setattr(manager, "async_get_clientsession", lambda _: session)
    monkeypatch.setattr(manager, "LIVE_POLL", 0.05)
    monkeypatch.setattr(manager, "ERROR_POLL", 0.05)
    monkeypatch.setattr(manager, "FLASH_SECONDS", 0.6)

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
        form["flow_id"], {"lights": [], "teams": [], "field_goals": False}
    )
    assert refused["errors"] == {"lights": "no_light", "teams": "no_team"}
    data = {
        "lights": ["light.all", "light.noma", "light.dead"],
        "phone": "notify.iphone",
        "teams": ["Canadiens", "Bengals", "Bruins"],
        "field_goals": False,
        **answers,
    }
    done = await flows.async_configure(form["flow_id"], data)
    assert done["type"] == "create_entry", done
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


async def watch(w, team, score="0", eid="1"):
    w.events = [event(TEAMS[team][2], score, eid=eid)]
    await w.do("select", "select_option", "team", option=team)
    await w.do("number", "set_value", "delay", value=0)
    await w.until(lambda: w.manager.game and w.manager.game.state == "in")


def test_goal_flashes_and_restores(tmp_path, monkeypatch):
    async def scenario(w):
        reg = er.async_get(w.hass)
        assert reg.async_get("text.g1_scene").disabled_by is None
        before = looks(w)
        await watch(w, "Canadiens", "2")
        await asyncio.sleep(0.3)
        assert not w.scenes(), "the first score seen is not a goal"
        assert w.state("sensor", "game") == "Match en cours contre XXX"
        w.events = [event("MTL", "3")]
        await w.until(w.scenes)
        await w.until(lambda: not w.manager._flash_lock.locked())
        assert w.scenes() == [effects.CANADIENS_CODE]
        rgb = {tuple(d["rgb_color"]) for n, d in w.calls if "rgb_color" in d}
        assert {(0, 0, 255), (255, 255, 255), (0, 0, 0)} <= rgb
        assert not any("light.dead" in str(d["entity_id"]) for _, d in w.calls)
        await asyncio.sleep(0.2)
        assert looks(w) == before
        # A refused goal is silent, the next real one flashes.
        w.calls.clear()
        w.events = [event("MTL", "2")]
        await asyncio.sleep(0.3)
        assert not w.scenes()
        w.events = [event("MTL", "3")]
        await w.until(w.scenes)

    run(scenario, tmp_path, monkeypatch)


def test_feed_hiccup_is_not_a_goal(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Canadiens", "3")
        for score in ("0", "3", None, "3"):
            w.events = [event("MTL", score)]
            await asyncio.sleep(0.25)
        assert not w.scenes()

    run(scenario, tmp_path, monkeypatch)


def test_overtime_goal_that_ends_the_game(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Canadiens", "2")
        w.next = event("MTL", None, "pre", eid="2", hours=48)
        w.events = [event("MTL", "3", "post")]
        await w.until(w.scenes)

    run(scenario, tmp_path, monkeypatch)


def test_opponent_goals_only_when_asked(tmp_path, monkeypatch):
    async def scenario(w):
        def score(own, other, state="in"):
            w.events = [event("MTL", own, state, other=("BOS", other, "ffb81c"))]

        await watch(w, "Canadiens", "0")
        score("0", "0")
        w.events[0]["id"] = "5"
        await w.until(lambda: w.manager.opponent == "Bruins")
        assert w.state("sensor", "game") == "Match en cours contre Bruins"
        assert w.state("switch", "opponent") == "off"
        score("0", "0")
        await asyncio.sleep(0.2)
        score("0", "1")
        await asyncio.sleep(0.3)
        assert not w.scenes()

        await w.do("switch", "turn_on", "opponent")
        await asyncio.sleep(0.2)
        assert not w.scenes(), "turning it on does not replay an old goal"
        before = looks(w)
        score("0", "2")
        await w.until(w.scenes)
        gold = effects.build("Bruins", "Équipe", []).code
        assert w.scenes() == [gold]
        await w.until(lambda: not w.manager._flash_lock.locked())
        await asyncio.sleep(0.2)
        assert looks(w) == before

        score("1", "2")
        await w.until(lambda: len(w.scenes()) == 2)
        assert w.scenes()[1] == effects.CANADIENS_CODE

        # Turned off while waiting for the TV: nothing plays.
        await w.until(lambda: not w.manager._flash_lock.locked())
        await w.do("number", "set_value", "delay", value=1)
        score("1", "3")
        await w.until(lambda: w.manager._goals)
        await w.do("switch", "turn_off", "opponent")
        await asyncio.sleep(1.3)
        assert len(w.scenes()) == 2

        # Their overtime winner ends the game and still counts.
        await w.do("switch", "turn_on", "opponent")
        await w.do("number", "set_value", "delay", value=0)
        score("1", "4", "post")
        await w.until(lambda: len(w.scenes()) == 3)

    run(scenario, tmp_path, monkeypatch)


def color(w, light):
    return w.hass.states.get(f"light.{light}").attributes["rgb_color"]


def text(w, bulb):
    return w.hass.states.get(f"text.{bulb}_scene").state


def fading(w, bulb):
    return w.hass.states.get(f"light.{bulb}").attributes["effect"] == "Scene"


def test_ambience_during_the_game(tmp_path, monkeypatch):
    async def scenario(w):
        # One bulb starts off, another in its own scene.
        old = w.hass.states.get("light.g1")
        w.hass.states.async_set("light.g1", "on", {**old.attributes, "effect": "Scene"})
        old = w.hass.states.get("light.noma")
        w.hass.states.async_set("light.noma", "off", old.attributes)
        before = looks(w)

        def play(own="0", state="in"):
            w.events = [event("MTL", own, state, other=("BOS", "0", "ffb81c"))]

        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await asyncio.sleep(0.2)
        assert looks(w) == before, "nothing without a game"
        w.next = event("MTL", None, "pre", eid="1", hours=30)
        await w.do("select", "select_option", "team", option="Canadiens")
        await w.until(lambda: w.manager.game)
        await asyncio.sleep(0.2)
        assert looks(w) == before, "nothing before the game"

        play()
        await w.do("number", "set_value", "delay", value=0)
        await w.do("select", "select_option", "team", option="Canadiens")
        await w.until(lambda: color(w, "noma") == (255, 0, 0) and fading(w, "g2"))
        # Blue, real white, red, in gradient mode, slow, at the bulb's own level.
        habs = (
            "0c0a0a0200f003e801610000000" + "00a0a02000000000000016103e8"
            "0a0a02000003e8016100000000"
        )
        assert text(w, "g1") == text(w, "g2") == habs
        assert w.hass.states.get("light.noma").state == "on"
        await w.do("number", "set_value", "fade_speed", value=3)
        await w.until(lambda: text(w, "g2") == habs.replace("0a0a02", "030302"))

        await w.do("select", "select_option", "ambience", option="Les deux équipes")
        await w.until(lambda: "0029" in text(w, "g2"))
        assert "00f0" in text(w, "g1") and color(w, "noma") == (255, 0, 0)

        # A goal flashes, then the ambience comes back.
        during, codes = looks(w), (text(w, "g1"), text(w, "g2"))
        w.calls.clear()
        play("1")
        await w.until(lambda: effects.CANADIENS_CODE in w.scenes())
        await w.until(lambda: not w.manager._flash_lock.locked())
        await asyncio.sleep(0.2)
        assert looks(w) == during and (text(w, "g1"), text(w, "g2")) == codes

        # The end waits for the TV, then everything is as before.
        play("1", "post")
        await w.until(lambda: "Match en cours" not in w.state("sensor", "game"))
        await asyncio.sleep(0.5)
        assert looks(w) == during
        await w.until(lambda: w.manager._ambient is None, 6)
        after = looks(w)
        assert after["light.g2"] == before["light.g2"]
        assert after["light.g1"] == before["light.g1"]
        assert text(w, "g1") == "0c0000"
        # An unlit bulb has no colour to give back.
        assert after["light.noma"][0] == "off"

    run(scenario, tmp_path, monkeypatch)


def test_ambience_places_teams_and_dominant_colours(tmp_path, monkeypatch):
    async def scenario(w):
        w.events = [event("MTL", other=("BOS", "0", "ffb81c"))]
        await w.do("select", "select_option", "ambience", option="Les deux équipes")
        await w.do("select", "select_option", "team", option="Canadiens")
        await w.until(lambda: fading(w, "g1") and color(w, "dead") != (5, 5, 5))
        await asyncio.sleep(0.2)
        # Chosen lamps are the opponent's, and only those.
        assert "0029" in text(w, "g2") and "00f0" in text(w, "g1")
        # Without a scene engine: one main colour each.
        assert color(w, "noma") == (255, 0, 0)
        assert color(w, "dead") == (0, 0, 255)
        assert color(w, "extra")[0] == 255 and color(w, "extra")[2] < 40

    def bulbs(hass):
        for light in ("dead", "extra"):
            hass.states.async_set(f"light.{light}", "on", {"rgb_color": (5, 5, 5)})

    run(
        scenario,
        tmp_path,
        monkeypatch,
        setup=bulbs,
        opponent_lights=["light.g2", "light.extra"],
    )


def test_ambience_stops_on_request(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        for key, off, on in (
            ("ambience", "Aucune", "Mon équipe"),
            ("team", "Aucun", "Canadiens"),
        ):
            await watch(w, "Canadiens")
            await w.do("select", "select_option", "ambience", option="Mon équipe")
            await w.until(lambda: color(w, "noma") == (255, 0, 0))
            await w.do("select", "select_option", key, option=off)
            await w.until(lambda: w.manager._ambient is None)
            assert looks(w) == before
        # A lamp turned off by hand stays off, and is not coloured again.
        await watch(w, "Canadiens")
        await w.until(lambda: color(w, "noma") == (255, 0, 0))
        noma = w.hass.states.get("light.noma")
        w.hass.states.async_set("light.noma", "off", noma.attributes)
        await asyncio.sleep(0.3)
        assert w.hass.states.get("light.noma").state == "off"
        await w.do("select", "select_option", "team", option="Aucun")
        await w.until(lambda: w.manager._ambient is None)
        assert w.hass.states.get("light.noma").state == "off"

    run(scenario, tmp_path, monkeypatch)


def test_ambience_survives_reload_and_a_crash(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await watch(w, "Canadiens")
        await w.until(lambda: color(w, "noma") == (255, 0, 0))
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        stored = await w.manager._store.async_load()
        assert len(stored["states"]) == 3

        # A new start with the bulbs still coloured, as after a power cut.
        fresh = manager.SportLights(w.hass, entry)
        await fresh.load()
        fresh.start(w.hass)
        await w.until(lambda: fresh._ambient is None)
        assert looks(w) == before
        w.manager._ambient = None

        await w.hass.config_entries.async_reload(entry.entry_id)
        await w.until(lambda: color(w, "noma") == (255, 0, 0))
        await w.hass.config_entries.async_unload(entry.entry_id)
        assert looks(w) == before

    run(scenario, tmp_path, monkeypatch)


def test_ambience_reaches_a_late_bulb_and_the_test_button(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        # Works with the ambience set to none, and stops on a second press.
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: fading(w, "g1") and "Pèse encore" in w.messages[-1])
        assert color(w, "noma") == (255, 0, 0)
        # Settings follow live, and a goal can be tried on top.
        await w.do("number", "set_value", "fade_speed", value=2)
        await w.until(lambda: text(w, "g1").startswith("0c020202"))
        fade = text(w, "g1")
        await w.do("button", "press", "test")
        assert effects.CANADIENS_CODE in w.scenes()
        assert fading(w, "g1") and text(w, "g1") == fade
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: w.manager._preview.done())
        assert looks(w) == before
        # Left alone, it ends by itself.
        monkeypatch.setattr(manager, "PREVIEW_SECONDS", 0.2)
        await w.do("select", "select_option", "ambience", option="Les deux équipes")
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: "Pas d'adversaire" in w.messages[-1])
        await w.until(lambda: w.manager._preview.done())
        assert looks(w) == before
        await w.do("select", "select_option", "ambience", option="Mon équipe")
        await watch(w, "Canadiens")
        await w.until(lambda: color(w, "noma") == (255, 0, 0))
        w.hass.states.async_set("light.dead", "on", {"rgb_color": (5, 5, 5)})
        await w.until(lambda: color(w, "dead") == (0, 0, 255))

    run(scenario, tmp_path, monkeypatch)


def test_ambience_button_during_a_game(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        await watch(w, "Canadiens")
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: fading(w, "g1"))
        await asyncio.sleep(0.4)
        assert fading(w, "g1"), "reading the score does not cut it short"
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        await w.hass.config_entries.async_unload(entry.entry_id)
        assert looks(w) == before

    run(scenario, tmp_path, monkeypatch)


def test_choice_goes_back_to_none_after_the_game(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Canadiens", "2")
        w.next = event("MTL", None, "pre", eid="2", hours=48)
        w.events = [event("MTL", "3", "post")]
        await w.until(w.scenes)
        assert w.state("select", "team") == "Canadiens", "not before the TV shows it"
        await w.until(lambda: w.state("select", "team") == "Aucun", 6)
        assert not w.manager._goals and w.manager._timer is None

    run(scenario, tmp_path, monkeypatch)


def test_choice_kept_when_asked(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Canadiens", "2")
        w.next = event("MTL", None, "pre", eid="2", hours=48)
        w.events = [event("MTL", "2", "post")]
        await w.until(lambda: w.manager._ending)
        await w.until(lambda: w.manager._ending.done())
        assert w.state("select", "team") == "Canadiens"

    run(scenario, tmp_path, monkeypatch, stop_after=False)


def test_board_moving_to_the_next_day_keeps_the_game(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Canadiens", "2")
        w.next = event("MTL", None, "pre", eid="2", hours=20)
        w.single = event("MTL", "2")
        w.events = [event("BOS", eid="9", hours=20, state="pre")]
        await asyncio.sleep(0.3)
        assert "Match en cours" in w.state("sensor", "game")
        w.single = event("MTL", "3", "post")
        await w.until(w.scenes)

    run(scenario, tmp_path, monkeypatch)


def test_goals_from_a_long_sleep_are_old_news(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Canadiens", "1")
        w.manager._read_at -= timedelta(hours=1)
        w.events = [event("MTL", "4")]
        await asyncio.sleep(0.4)
        assert not w.scenes()
        w.events = [event("MTL", "5")]
        await w.until(w.scenes)

    run(scenario, tmp_path, monkeypatch)


def test_utah_under_both_its_names(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Mammoth")
        for i, abbr in enumerate(("UTA", "UTAH"), 1):
            w.events = [event(abbr, str(i))]
            await w.until(lambda i=i: len(w.scenes()) == i, 6)
        assert TEAMS["Mammoth"][2] == "UTAH"

    run(scenario, tmp_path, monkeypatch, teams=["Mammoth"])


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
        assert effects.CANADIENS_CODE in w.scenes()
        assert looks(w)["light.g1"] == before["light.g1"]
        await w.do("button", "press", "test")

    run(scenario, tmp_path, monkeypatch)


def test_one_globe_and_one_noma_show_both_teams(tmp_path, monkeypatch):
    async def scenario(w):
        w.next = event("MTL", None, "pre", hours=5, other=("BOS", None, None))
        await w.do("select", "select_option", "ambience", option="Les deux équipes")
        await w.do("select", "select_option", "team", option="Canadiens")
        await w.until(lambda: w.manager.opponent == "Bruins")
        await w.do("button", "press", "test_ambience")
        await w.until(lambda: fading(w, "g1") and color(w, "noma") != (1, 2, 3))
        assert "00f0" in text(w, "g1")
        assert color(w, "noma")[0] == 255 and color(w, "noma")[2] < 40

    run(scenario, tmp_path, monkeypatch, lights=["light.noma", "light.g1"])


def test_football(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Bengals", "0")
        for score in ("3", "4"):
            w.events = [event("CIN", score)]
            await asyncio.sleep(0.2)
        assert not w.scenes()
        w.events = [event("CIN", "10")]
        await w.until(w.scenes)
        assert "0012" in w.scenes()[0]

    run(scenario, tmp_path, monkeypatch)


def test_field_goals_when_asked(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Bengals", "0")
        w.events = [event("CIN", "3")]
        await w.until(w.scenes)

    run(scenario, tmp_path, monkeypatch, field_goals=True)


def test_changing_team_during_the_wait_cancels(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Canadiens", "0")
        await w.do("number", "set_value", "delay", value=1)
        w.events = [event("MTL", "1")]
        await w.until(lambda: w.manager._goals)
        await w.do("select", "select_option", "team", option="Aucun")
        await asyncio.sleep(1.3)
        assert not w.scenes()
        asked = w.requests
        await asyncio.sleep(0.3)
        assert w.requests == asked, "nothing is read when no team is chosen"

    run(scenario, tmp_path, monkeypatch)


def test_test_button_and_every_mood(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        for mood in EFFECTS:
            await w.do("select", "select_option", "effect", option=mood)
            await w.do("button", "press", "test")
            assert looks(w) == before
        assert len(set(w.scenes())) == 4
        assert w.messages == ["Canadiens : 3 ampoule(s)."] * 4
        for light in ("g1", "g2", "noma"):
            w.hass.states.async_set(f"light.{light}", "unavailable")
        await w.do("button", "press", "test")
        assert w.messages[-1] == "Aucune lumière disponible."

    run(scenario, tmp_path, monkeypatch)


def test_bulb_already_playing_its_own_scene(tmp_path, monkeypatch):
    async def scenario(w):
        s = w.hass.states.get("light.g1")
        w.hass.states.async_set("light.g1", "on", {**s.attributes, "effect": "Scene"})
        await w.do("button", "press", "test")
        assert w.hass.states.get("text.g1_scene").state == "0c0000"
        assert w.hass.states.get("light.g1").attributes["effect"] == "Scene"

    run(scenario, tmp_path, monkeypatch)


def test_calibration(tmp_path, monkeypatch):
    async def scenario(w):
        await w.do("button", "press", "calibrate")
        assert "attends que le match commence" in w.messages[-1]
        await watch(w, "Canadiens", "0")
        await w.do("button", "press", "calibrate")
        w.events = [event("MTL", "0", clock="19:55")]
        await w.until(lambda: "19:55" in w.messages[-1])
        await asyncio.sleep(1)
        await w.do("button", "press", "calibrate")
        await w.until(lambda: "réglé" in w.messages[-1])
        assert w.state("number", "delay") == "11"

    run(scenario, tmp_path, monkeypatch)


def test_next_game_and_outage(tmp_path, monkeypatch):
    async def scenario(w):
        w.next = event("MTL", None, "pre", eid="7", hours=30)
        await w.do("select", "select_option", "team", option="Canadiens")
        await w.until(lambda: "Prochain" in w.state("sensor", "game"))
        await w.until(lambda: w.messages and "Prochain" in w.messages[-1])
        w.broken = True
        await w.do("select", "select_option", "team", option="Bruins")
        await w.until(lambda: "inaccessible" in w.state("sensor", "game"))
        w.broken = False
        w.events = [event("BOS")]
        await w.until(lambda: "Match en cours" in w.state("sensor", "game"))

    run(scenario, tmp_path, monkeypatch)


def test_outage_during_a_game_does_not_lose_the_goal(tmp_path, monkeypatch):
    async def scenario(w):
        await watch(w, "Canadiens", "1")
        w.broken = True
        await w.until(lambda: "inaccessible" in w.state("sensor", "game"))
        w.events = [event("MTL", "2")]
        w.broken = False
        await w.until(w.scenes, 12)

    monkeypatch.setattr(manager, "ERROR_POLL", 0.05)
    run(scenario, tmp_path, monkeypatch)


def test_choices_survive_a_restart(tmp_path, monkeypatch):
    async def scenario(w):
        await w.until(lambda: w.manager.game is not None or w.requests)
        assert w.state("select", "team") == "Bengals"
        assert w.state("select", "effect") == "Party"
        assert w.state("number", "delay") == "33"
        assert w.state("switch", "opponent") == "on"
        await asyncio.sleep(0.2)
        assert not w.messages

    run(
        scenario,
        tmp_path,
        monkeypatch,
        restore={
            "select.sport_lights_watching": "Bengals",
            "select.sport_lights_effect": "Party",
            "number.sport_lights_tv_delay": "33",
            "switch.sport_lights_opponent_effects": "on",
        },
    )


def test_options_reload_and_removal(tmp_path, monkeypatch):
    async def scenario(w):
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        await watch(w, "Canadiens")
        form = await w.hass.config_entries.options.async_init(entry.entry_id)
        await w.hass.config_entries.options.async_configure(
            form["flow_id"],
            {"lights": ["light.noma"], "teams": ["Oilers"], "field_goals": False},
        )
        await w.hass.async_block_till_done()
        state = w.hass.states.get(w.eid("select", "team"))
        assert state.attributes["options"] == ["Aucun", "Oilers"]
        said = len(w.messages)
        await w.do("button", "press", "test")
        assert len(w.messages) == said, "the phone was cleared"
        assert not w.scenes()
        await w.hass.config_entries.async_remove(entry.entry_id)
        asked = w.requests
        await asyncio.sleep(0.3)
        assert w.requests == asked

    run(scenario, tmp_path, monkeypatch)


def test_reload_during_a_flash_restores(tmp_path, monkeypatch):
    async def scenario(w):
        before = looks(w)
        await watch(w, "Canadiens")
        w.events = [event("MTL", "1")]
        await w.until(w.scenes)
        entry = w.hass.config_entries.async_entries(DOMAIN)[0]
        await w.hass.config_entries.async_reload(entry.entry_id)
        await asyncio.sleep(1.3)
        assert looks(w) == before

    run(scenario, tmp_path, monkeypatch)


def test_effect_codes():
    slow = "0c46460100f003e803e80000000046460100000000000003e803e8464601000003e803e800000000"
    pal = effects.team_colors("Canadiens", [])
    assert "0c" + "".join(effects._unit(c, 70, False) for c in pal) == slow
    for team in TEAMS:
        for mood in EFFECTS:
            for reported in ([], ["000000"], ["002d62", "c8102e"], ["bad"]):
                effect = effects.build(team, mood, reported)
                assert (len(effect.code) - 2) % 26 == 0
                assert effect.colors
                assert (len(effect.code) - 2) // 26 <= 8


def test_ambience_colours():
    for team in TEAMS:
        for reported in ([], ["000000"], ["002d62", "c8102e"], ["bad"]):
            palette = effects.ambience(team, reported)
            assert effects.DARK not in palette
            assert 1 <= len(effects.dominants(team, palette)) <= 2
            code = effects.fade(palette, 1, 5000)
            assert (len(code) - 2) % 26 == 0 and len(code) <= 210
    bengals = effects.dominants("Bengals", effects.ambience("Bengals", []))
    assert bengals[0][0] == 255 and bengals[1] == (255, 255, 255)


def test_every_team_has_its_colours():
    for team in TEAMS:
        palette = effects.ambience(team, [])
        if team in ("Kings", "Raiders"):  # black and silver
            assert palette == [effects.WHITE]
            continue
        first, second = effects.dominants(team, palette)
        assert first != second and first != (255, 255, 255), team
        hues = [color[0] for color in palette if color != effects.WHITE]
        assert len(hues) == 1 or effects._hue_gap(*hues) >= 20, team
    # A team we do not know uses what ESPN says, twins and black left out.
    assert len(effects.ambience("?", ["2f95dd", "4b92db"])) == 2
    assert len(effects.ambience("?", ["04407f", "c60c30"])) == 3
    assert effects.ambience("?", ["000000"]) == [effects.WHITE]


def test_parser():
    assert len(NHL) == 32 and len(NFL) == 32
    old, new = event("MTL", "1", "post", "1", hours=-20), event("MTL", eid="2")
    assert espn.parse_events([old, new], "MTL").game.event_id == "2"
    odd = copy.deepcopy(new)
    odd["competitions"][0]["competitors"][0]["score"] = {"value": 4.0}
    assert espn.parse_events([odd], "MTL").game.score == 4
    assert espn.parse_events(None, "MTL").game is None
    assert espn.parse_events([{}], "MTL").game is None
    try:
        espn.parse_events(["?"], "MTL")
    except espn.EspnError:
        pass
    else:
        raise AssertionError("a strange answer must be reported as an ESPN error")
