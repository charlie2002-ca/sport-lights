"""Calibrate and test buttons."""

from homeassistant.components.button import ButtonEntity

from .entity import SportLightsEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Add the buttons."""
    async_add_entities([CalibrateButton(entry, "calibrate"), TestButton(entry, "test")])


class CalibrateButton(SportLightsEntity, ButtonEntity):
    """Measure the TV delay in two presses."""

    async def async_press(self) -> None:
        await self.manager.calibrate()


class TestButton(SportLightsEntity, ButtonEntity):
    """Flash right away."""

    async def async_press(self) -> None:
        await self.manager.test()
