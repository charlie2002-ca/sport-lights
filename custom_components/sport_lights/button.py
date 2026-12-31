"""Calibrate and test buttons."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory

from .entity import SportLightsEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the buttons."""
    async_add_entities(
        [
            CalibrateButton(entry, "calibrate"),
            ShiftButton(entry, "sooner", -5),
            ShiftButton(entry, "later", 5),
            GoalTestButton(entry, "test"),
            PenaltyTestButton(entry, "test_penalty"),
            AmbienceTestButton(entry, "test_ambience"),
            ResetColorsButton(entry, "reset_colors"),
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


class PenaltyTestButton(SportLightsEntity, ButtonEntity):
    """Show the penalty light right away."""

    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.manager.test_penalty()


class ShiftButton(SportLightsEntity, ButtonEntity):
    """Correct the delay when the stream drifts."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry, key: str, seconds: int) -> None:
        super().__init__(entry, key)
        self._seconds = seconds

    async def async_press(self) -> None:
        self.manager.shift(self._seconds)


class ResetColorsButton(SportLightsEntity, ButtonEntity):
    """Give the edited team its own colours back."""

    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.manager.reset_colors()
