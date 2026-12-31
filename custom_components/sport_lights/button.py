"""Calibrate and test buttons."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory

from .entity import SportLightsEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the buttons."""
    async_add_entities(
        [
            CalibrateButton(entry, "calibrate"),
            GoalTestButton(entry, "test"),
            AmbienceTestButton(entry, "test_ambience"),
        ]
    )


class CalibrateButton(SportLightsEntity, ButtonEntity):
    """Measure the TV delay in two presses."""

    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.manager.calibrate()


class GoalTestButton(SportLightsEntity, ButtonEntity):
    """Flash as for a goal, right away."""

    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.manager.test_goal()


class AmbienceTestButton(SportLightsEntity, ButtonEntity):
    """Show the ambience for a while; press again to stop."""

    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.manager.test_ambience()
