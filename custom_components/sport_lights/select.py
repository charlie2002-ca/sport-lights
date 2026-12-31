"""Game, side and mood selectors."""

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.start import async_at_started

from .colors import NO_COLOR, PICKS
from .const import (
    AMBIENCE_NONE,
    AMBIENCES,
    EFFECT_TEAM,
    EFFECTS,
    FADES,
    FIXED,
    ROLE_AUTO,
    ROLE_NONE,
    ROLE_WHITE,
    SPORTS,
    TEAMS,
)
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
            EditedTeamSelect(entry, "edited_team"),
            *(ColorSelect(entry, place) for place in range(3)),
        ]
    )

    @callback
    def add_lamps(_hass) -> None:
        """Add one selector per lamp, once groups can tell their members."""
        registry = er.async_get(hass)
        lamps = [
            LampSelect(entry, light) for light in entry.runtime_data.lights.bulbs()
        ]
        current = {lamp.unique_id for lamp in lamps}
        for old in er.async_entries_for_config_entry(registry, entry.entry_id):
            if (
                old.unique_id.startswith(f"{entry.entry_id}_lamp_")
                and old.unique_id not in current
            ):
                registry.async_remove(old.entity_id)
        async_add_entities(lamps)

    entry.async_on_unload(async_at_started(hass, add_lamps))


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


class LampSelect(SportLightsEntity, SelectEntity, RestoreEntity):
    """What one lamp shows during the ambience."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry, light: str) -> None:
        super().__init__(entry, f"lamp_{light}")
        self._light = light
        state = self.manager.hass.states.get(light)
        self._attr_translation_key = "lamp"
        self._attr_translation_placeholders = {"lamp": state.name if state else light}

    @property
    def options(self) -> list[str]:
        roles = self.manager.lights.roles_for(self._light)
        # A role kept from before stays valid while the lamp is getting ready.
        return list(dict.fromkeys([*roles, self.current_option]))

    @property
    def current_option(self) -> str:
        return self.manager.lights.role(self._light)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state in (ROLE_AUTO, ROLE_WHITE, ROLE_NONE, *FADES, *FIXED):
            self.manager.lights.roles[self._light] = last.state
            self.manager.refresh_ambience()

    async def async_select_option(self, option: str) -> None:
        self.manager.choose_role(self._light, option)


class EditedTeamSelect(SportLightsEntity, SelectEntity):
    """The team whose colours the next three lists change."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = sorted(TEAMS.values())

    @property
    def current_option(self) -> str | None:
        team = self.manager.editing
        return team if team in self.options else None

    async def async_select_option(self, option: str) -> None:
        self.manager.edit_team(option)


class ColorSelect(SportLightsEntity, SelectEntity):
    """One of a team's three colours."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry, place: int) -> None:
        super().__init__(entry, f"color_{place + 1}")
        self._place = place
        # A team keeps at least one colour.
        self._attr_options = [*([NO_COLOR] if place else []), *PICKS]

    @property
    def current_option(self) -> str:
        return self.manager.team_colors[self._place]

    async def async_select_option(self, option: str) -> None:
        await self.manager.pick_color(self._place, option)
