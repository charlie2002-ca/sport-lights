"""Game, side and mood selectors."""

from homeassistant.components.select import SelectEntity
from homeassistant.helpers.restore_state import RestoreEntity

from .const import AMBIENCE_NONE, AMBIENCES, EFFECT_TEAM, EFFECTS, SPORTS
from .entity import SportLightsEntity
from .manager import Resume


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the selectors."""
    async_add_entities(
        [
            AmbienceSelect(entry, "ambience"),
            GameSelect(entry, "watching"),
            SideSelect(entry, "side"),
            EffectSelect(entry, "effect"),
        ]
    )


class GameSelect(SportLightsEntity, SelectEntity, RestoreEntity):
    """The game being watched."""

    @property
    def options(self) -> list[str]:
        return self.manager.game_options

    @property
    def current_option(self) -> str:
        return self.manager.game_label

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {**self.manager.memory, "side": self.manager.side}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and "event_id" in last.attributes:
            memory = {
                key: str(last.attributes.get(key, ""))
                for key in ("league", "event_id", "day", "side")
            }
            if memory["league"] in SPORTS:
                self.manager.resume(Resume(label=last.state, **memory))

    async def async_select_option(self, option: str) -> None:
        self.manager.choose_game(option)


class SideSelect(SportLightsEntity, SelectEntity):
    """The team cheered for; kept with the game."""

    @property
    def options(self) -> list[str]:
        return self.manager.side_options

    @property
    def current_option(self) -> str:
        return self.manager.side

    async def async_select_option(self, option: str) -> None:
        self.manager.choose_side(option)


class EffectSelect(SportLightsEntity, SelectEntity, RestoreEntity):
    """The mood."""

    _attr_options = EFFECTS

    @property
    def current_option(self) -> str:
        return self.manager.effect

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self.manager.effect = (
            last.state if last and last.state in EFFECTS else EFFECT_TEAM
        )

    async def async_select_option(self, option: str) -> None:
        self.manager.effect = option
        self.async_write_ha_state()


class AmbienceSelect(SportLightsEntity, SelectEntity, RestoreEntity):
    """Team colours from the choice of a game to its end."""

    _attr_options = AMBIENCES

    @property
    def current_option(self) -> str:
        return self.manager.ambience

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self.manager.ambience = (
            last.state if last and last.state in AMBIENCES else AMBIENCE_NONE
        )

    async def async_select_option(self, option: str) -> None:
        self.manager.ambience = option
        self.async_write_ha_state()
        self.manager.refresh_ambience()
