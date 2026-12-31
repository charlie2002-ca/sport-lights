"""What else lights up besides goals for one's own team."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_ON
from homeassistant.helpers.restore_state import RestoreEntity

from .entity import SportLightsEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the switches."""
    async_add_entities(
        [
            Choice(entry, "opponent", "opponent_goals"),
            Choice(entry, "penalties", "penalty_light"),
        ]
    )


class Choice(SportLightsEntity, SwitchEntity, RestoreEntity):
    """A yes or no kept by the manager."""

    def __init__(self, entry, key: str, field: str) -> None:
        super().__init__(entry, key)
        self._field = field

    @property
    def is_on(self) -> bool:
        return getattr(self.manager, self._field)

    def _set(self, value: bool) -> None:
        setattr(self.manager, self._field, value)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if last := await self.async_get_last_state():
            self._set(last.state == STATE_ON)

    async def async_turn_on(self, **kwargs) -> None:
        self._set(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self._set(False)
        self.async_write_ha_state()
