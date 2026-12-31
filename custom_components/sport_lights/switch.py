"""Whether the other team's goals count too."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_ON
from homeassistant.helpers.restore_state import RestoreEntity

from .entity import SportLightsEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the switch."""
    async_add_entities([OpponentSwitch(entry, "opponent")])


class OpponentSwitch(SportLightsEntity, SwitchEntity, RestoreEntity):
    """Flash in the opponent's colours when it scores."""

    @property
    def is_on(self) -> bool:
        return self.manager.opponent_goals

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        return {"opponent": self.manager.opponent}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self.manager.opponent_goals = bool(last and last.state == STATE_ON)

    async def async_turn_on(self, **kwargs) -> None:
        self.manager.opponent_goals = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self.manager.opponent_goals = False
        self.async_write_ha_state()
