"""TV delay and fading speed."""

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import EntityCategory, UnitOfTime

from .const import MAX_DELAY
from .entity import SportLightsEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the numbers."""
    async_add_entities([DelayNumber(entry, "delay"), FadeSpeed(entry, "fade_speed")])


class DelayNumber(SportLightsEntity, RestoreNumber):
    """How far the TV is behind the live score."""

    _attr_entity_category = EntityCategory.CONFIG

    _attr_native_min_value = 0
    _attr_native_max_value = MAX_DELAY
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self) -> int:
        return self.manager.delay

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value is not None:
            self.manager.delay = int(last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        self.manager.delay = int(value)
        self.async_write_ha_state()


class FadeSpeed(SportLightsEntity, RestoreNumber):
    """How fast scene bulbs fade between team colours; low is slow."""

    _attr_entity_category = EntityCategory.CONFIG

    _attr_native_min_value = 1
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self) -> int:
        return self.manager.fade_speed

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value is not None:
            self.manager.fade_speed = int(last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        self.manager.fade_speed = int(value)
        self.async_write_ha_state()
        self.manager.refresh_ambience()
