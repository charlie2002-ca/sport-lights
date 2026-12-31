"""Game status, never the score, and how late ESPN is."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, UnitOfTime

from .entity import SportLightsEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the sensors."""
    async_add_entities([GameSensor(entry, "game"), LagSensor(entry, "lag")])


class GameSensor(SportLightsEntity, SensorEntity):
    """Whether the game is on, or when it starts."""

    @property
    def native_value(self) -> str:
        return self.manager.status


class LagSensor(SportLightsEntity, SensorEntity):
    """Seconds between a play and its arrival here; must stay under the delay."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    @property
    def native_value(self) -> int | None:
        return self.manager.lag
