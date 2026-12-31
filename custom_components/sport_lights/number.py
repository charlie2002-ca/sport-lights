"""Seconds, speed and brightness."""

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberEntityDescription,
    NumberMode,
    RestoreNumber,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime

from .const import MAX_DELAY, MAX_MARGIN
from .entity import SportLightsEntity
from .manager import SportLights


@dataclass(frozen=True, kw_only=True)
class Setting(NumberEntityDescription):
    """A number kept by the manager."""

    read: Callable[[SportLights], int]
    keep: Callable[[SportLights, int], None]  # when restored
    apply: Callable[[SportLights, int], None] | None = None  # when changed


def _set(name: str, inner: str | None = None) -> Callable[[SportLights, int], None]:
    def keep(manager: SportLights, value: int) -> None:
        setattr(getattr(manager, inner) if inner else manager, name, value)

    return keep


def _fade(manager: SportLights, value: int) -> None:
    manager.fade_speed = value
    manager.refresh_ambience()


SECONDS = {
    "entity_category": EntityCategory.CONFIG,
    "native_min_value": 0,
    "native_step": 1,
    "native_unit_of_measurement": UnitOfTime.SECONDS,
    "mode": NumberMode.BOX,
}
PERCENT = {
    "native_min_value": 1,
    "native_max_value": 100,
    "native_step": 1,
    "native_unit_of_measurement": PERCENTAGE,
    "mode": NumberMode.SLIDER,
}
SETTINGS = (
    # How far the TV is behind the arena.
    Setting(
        key="tv_delay",
        native_max_value=MAX_DELAY,
        read=lambda m: m.delay,
        keep=_set("delay"),
        **SECONDS,
    ),
    # Added to the delay, so that lights never spoil a goal.
    Setting(
        key="margin",
        native_max_value=MAX_MARGIN,
        read=lambda m: m.margin,
        keep=_set("margin"),
        **SECONDS,
    ),
    # How fast scene bulbs fade between team colours; low is slow.
    Setting(
        key="fade_speed",
        entity_category=EntityCategory.CONFIG,
        native_min_value=1,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.BOX,
        read=lambda m: m.fade_speed,
        keep=_set("fade_speed"),
        apply=_fade,
    ),
    Setting(
        key="intensity",
        read=lambda m: m.intensity,
        keep=_set("intensity"),
        apply=lambda m, value: m.dim(value),
        **PERCENT,
    ),
    Setting(
        key="flash_intensity",
        entity_category=EntityCategory.CONFIG,
        read=lambda m: m.lights.flash_intensity,
        keep=_set("flash_intensity", "lights"),
        **PERCENT,
    ),
)


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the numbers."""
    async_add_entities([SettingNumber(entry, setting) for setting in SETTINGS])


class SettingNumber(SportLightsEntity, RestoreNumber):
    """A number that survives restarts."""

    entity_description: Setting

    def __init__(self, entry, setting: Setting) -> None:
        super().__init__(entry, setting.key)
        self.entity_description = setting

    @property
    def native_value(self) -> int:
        return self.entity_description.read(self.manager)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value is not None:
            self.entity_description.keep(self.manager, int(last.native_value))

    async def async_set_native_value(self, value: float) -> None:
        setting = self.entity_description
        (setting.apply or setting.keep)(self.manager, int(value))
        self.async_write_ha_state()
