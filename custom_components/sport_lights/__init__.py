"""Sport Lights: flash the lights when your team scores, without spoilers."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.start import async_at_started

from .const import DOMAIN
from .manager import SportLights

PLATFORMS = [
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

type SportLightsEntry = ConfigEntry[SportLights]


async def async_setup_entry(hass: HomeAssistant, entry: SportLightsEntry) -> bool:
    """Set up from the form."""
    manager = entry.runtime_data = SportLights(hass, entry)
    await manager.lights.load()
    _forget_old_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(async_at_started(hass, manager.start))
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


def _forget_old_entities(hass: HomeAssistant, entry: SportLightsEntry) -> None:
    """Drop what version 2 replaced: the team list and the delay, now real time."""
    registry = er.async_get(hass)
    for domain, key in (("select", "team"), ("number", "delay")):
        if old := registry.async_get_entity_id(
            domain, DOMAIN, f"{entry.entry_id}_{key}"
        ):
            registry.async_remove(old)


async def _reload(hass: HomeAssistant, entry: SportLightsEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SportLightsEntry) -> bool:
    """Stop following the game."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.stop()
    return unloaded
