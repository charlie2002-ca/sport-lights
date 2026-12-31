"""One short form."""

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_FIELD_GOALS,
    CONF_LIGHTS,
    CONF_OPPONENT_LIGHTS,
    CONF_PHONE,
    CONF_STOP_AFTER,
    CONF_TEAMS,
    DEFAULT_TEAMS,
    DOMAIN,
    TEAMS,
)


def _schema(current: dict) -> vol.Schema:
    phone = current.get(CONF_PHONE)
    return vol.Schema(
        {
            vol.Required(
                CONF_LIGHTS, default=current.get(CONF_LIGHTS, vol.UNDEFINED)
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="light", multiple=True)
            ),
            vol.Optional(
                CONF_OPPONENT_LIGHTS,
                description={"suggested_value": current.get(CONF_OPPONENT_LIGHTS)},
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="light", multiple=True)
            ),
            vol.Optional(
                CONF_PHONE, description={"suggested_value": phone}
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="notify", integration="mobile_app")
            ),
            vol.Required(
                CONF_TEAMS, default=current.get(CONF_TEAMS, DEFAULT_TEAMS)
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=sorted(TEAMS),
                    multiple=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_FIELD_GOALS, default=current.get(CONF_FIELD_GOALS, False)
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_STOP_AFTER, default=current.get(CONF_STOP_AFTER, True)
            ): selector.BooleanSelector(),
        }
    )


def _errors(data: dict) -> dict[str, str]:
    errors = {}
    if not data.get(CONF_LIGHTS):
        errors[CONF_LIGHTS] = "no_light"
    if not data.get(CONF_TEAMS):
        errors[CONF_TEAMS] = "no_team"
    return errors


class SportLightsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for lights, a phone and teams."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Show the form."""
        errors = _errors(user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            return self.async_create_entry(title="Sport Lights", data=user_input)
        return self.async_show_form(
            step_id="user", data_schema=_schema(user_input or {}), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Allow changing the answers."""
        return SportLightsOptionsFlow()


class SportLightsOptionsFlow(OptionsFlow):
    """The same form again."""

    async def async_step_init(self, user_input=None):
        """Show the form."""
        errors = _errors(user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            # Written out so that a cleared field wins over the first answer.
            return self.async_create_entry(
                data={CONF_PHONE: None, CONF_OPPONENT_LIGHTS: [], **user_input}
            )
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init", data_schema=_schema(user_input or current), errors=errors
        )
