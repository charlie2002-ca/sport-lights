"""Game status, never the score."""

from homeassistant.components.sensor import SensorEntity

from .entity import SportLightsEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the status."""
    async_add_entities([GameSensor(entry, "game")])


class GameSensor(SportLightsEntity, SensorEntity):
    """Whether a game is on, or when the next one is."""

    @property
    def native_value(self) -> str:
        return self.manager.status
