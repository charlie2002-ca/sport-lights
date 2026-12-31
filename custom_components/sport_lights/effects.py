"""Turn a team and a mood into bulb instructions. No Home Assistant imports."""

from __future__ import annotations

import colorsys
from dataclasses import dataclass

from .colors import COLORS
from .const import EFFECT_CALM, EFFECT_GOAL_LIGHT, EFFECT_PARTY

# The ambiance captured from the owner's bulb, kept byte for byte.
CANADIENS_CODE = (
    "0c5f5f0100f003e803e8000000005f5f0100000000000003e803e85f5f01000003e803e800000000"
)

SPEED = 70
CALM_SPEED = 40
WHITE = "white"  # the bulb's real white LEDs
DARK = "dark"

RGB = tuple[int, int, int]


@dataclass(frozen=True)
class Effect:
    """One goal effect, for bulbs that play a Tuya scene and for the others."""

    code: str
    colors: list[RGB]
    step: float
    blackout: bool


def _unit(color, speed: int, calm: bool) -> str:
    head = f"{speed:02x}{speed:02x}{'02' if calm else '01'}"
    if color == WHITE:
        return f"{head}00000000000003e803e8"
    if color == DARK:
        return f"{head}00000000000a00000000"
    hue, saturation = color
    return f"{head}{hue:04x}{saturation:04x}03e800000000"


def _to_rgb(color) -> RGB:
    if color == WHITE:
        return (255, 255, 255)
    r, g, b = colorsys.hsv_to_rgb(color[0] / 360, color[1] / 1000, 1)
    return (round(r * 255), round(g * 255), round(b * 255))


# Tuned by eye on real bulbs; the Canadiens' order is the owner's own ambiance.
OWN_COLORS = {
    "Canadiens": [(240, 1000), WHITE, (0, 1000)],
    "Bengals": [(18, 1000), DARK, WHITE, DARK],
}


def _hue_gap(one: int, other: int) -> int:
    gap = abs(one - other) % 360
    return min(gap, 360 - gap)


def team_colors(name: str, reported: list[str]) -> list:
    """Return vivid colours: a bulb cannot show navy, and black is just off."""
    if name in OWN_COLORS:
        return list(OWN_COLORS[name])
    bright, dark = [], False
    for value in COLORS.get(name, reported):
        try:
            r, g, b = bytes.fromhex(value.lstrip("#"))
        except (ValueError, AttributeError):
            continue
        hue, saturation, brightness = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if brightness < 0.16:
            dark = True
        elif saturation >= 0.25:
            degrees = round(hue * 360) % 360
            if 200 <= degrees < 230 and brightness < 0.6:
                degrees = 230  # navy at full brightness would look sky blue
            elif degrees >= 344 or degrees <= 5:
                degrees = 0  # and crimson would look pink
            color = (degrees, max(850, round(saturation * 1000)))
            # Two shades of one colour look the same on a bulb.
            if all(_hue_gap(color[0], other[0]) >= 20 for other in bright):
                bright.append(color)
    bright.append(WHITE)
    if dark or len(bright) == 1:
        return [item for color in bright for item in (color, DARK)]
    return bright


def build(name: str, mood: str, reported: list[str]) -> Effect:
    """Return the effect for a team and mood."""
    calm = mood == EFFECT_CALM
    if mood == EFFECT_GOAL_LIGHT:
        palette = [(0, 1000), DARK]
    elif mood == EFFECT_PARTY:
        palette = [(300, 1000), (60, 1000), (180, 1000), (120, 1000)]
    else:
        palette = team_colors(name, reported)
    if name == "Canadiens" and mood not in (
        EFFECT_CALM,
        EFFECT_GOAL_LIGHT,
        EFFECT_PARTY,
    ):
        code = CANADIENS_CODE
    else:
        speed = CALM_SPEED if calm else SPEED
        code = "0c" + "".join(_unit(color, speed, calm) for color in palette)
    return Effect(
        code=code,
        colors=[_to_rgb(color) for color in palette if color != DARK],
        step=1.0 if calm else 0.25,
        blackout=not calm,
    )


def ambience(name: str, reported: list[str]) -> list:
    """Return the team's colours a bulb can show, in fading order."""
    return [color for color in team_colors(name, reported) if color != DARK]


def dominants(name: str, palette: list) -> list[RGB]:
    """Return the two main colours; white only when there is no second one."""
    vivid = [color for color in palette if color != WHITE]
    if name == "Canadiens":
        vivid.reverse()  # red first, for a single bulb
    if len(vivid) < 2 and WHITE in palette:
        vivid.append(WHITE)
    return [_to_rgb(color) for color in vivid[:2]]


def fade(palette: list, speed: int, level: int) -> str:
    """Return a scene fading through the colours at a 0-1000 brightness."""
    head = f"{speed:02x}{speed:02x}02"  # 02 is Tuya's gradient mode
    level = max(10, min(1000, level))
    units = [
        f"{head}000000000000{level:04x}03e8"
        if color == WHITE
        else f"{head}{color[0]:04x}{color[1]:04x}{level:04x}00000000"
        for color in palette
    ]
    return "0c" + "".join(units)


AMBER = (38, 1000)
AMBER_RGB = _to_rgb(AMBER)


def amber(level: int) -> str:
    """Return a still scene, the yellow-orange of a flag."""
    level = max(10, min(1000, level))
    return f"0c0a0a00{AMBER[0]:04x}{AMBER[1]:04x}{level:04x}00000000"
