"""Each team's colours, main one first.

Taken from ESPN in December 2026. A few are adjusted because a bulb shows them
badly: burgundy turns pink, midnight green turns cyan, near-black says nothing.
"""

COLORS = {
    # NHL
    "Avalanche": ("8a0017", "005ea3"),
    "Blackhawks": ("e31937", "000000"),
    "Blue Jackets": ("002d62", "e31937"),
    "Blues": ("0070b9", "fdb71a"),
    "Bruins": ("fdb71a", "000000"),
    "Canucks": ("003e7e", "008752"),
    "Capitals": ("d71830", "0b1f41"),
    "Devils": ("e30b2b", "000000"),
    "Ducks": ("fc4c02", "000000"),
    "Flames": ("dd1a32", "f1be48"),
    "Flyers": ("fe5823", "000000"),
    "Golden Knights": ("b4975a", "000000"),
    "Hurricanes": ("e30426", "000000"),
    "Islanders": ("00529b", "f47d31"),
    "Jets (Winnipeg)": ("002d62", "c41230"),
    "Kings": ("a2aaad", "000000"),
    "Kraken": ("000d33", "a3dce4"),
    "Lightning": ("003e7e", "ffffff"),
    "Mammoth": ("7ab2e1", "000000"),
    "Maple Leafs": ("003e7e", "ffffff"),
    "Oilers": ("ff4c00", "00205b"),
    "Panthers (Floride)": ("e51937", "002d62"),
    "Penguins": ("fdb71a", "000000"),
    "Predators": ("fdba31", "002d62"),
    "Rangers": ("0056ae", "e51937"),
    "Red Wings": ("e30526", "ffffff"),
    "Sabres": ("00468b", "fdb71a"),
    "Senators": ("dd1a32", "b79257"),
    "Sharks": ("00788a", "000000"),
    "Stars": ("20864c", "000000"),
    "Wild": ("124734", "ae122a"),
    # NFL
    "49ers": ("aa0000", "b3995d"),
    "Bears": ("0b1c3a", "e64100"),
    "Bills": ("00338d", "d50a0a"),
    "Broncos": ("fc4c02", "0a2343"),
    "Browns": ("ff3c00", "472a08"),
    "Buccaneers": ("bd1c36", "3e3a35"),
    "Cardinals": ("a40227", "ffffff"),
    "Chargers": ("0080c6", "ffc20e"),
    "Chiefs": ("e31837", "ffb612"),
    "Colts": ("003b75", "ffffff"),
    "Commanders": ("5a1414", "ffb612"),
    "Cowboys": ("002a5c", "b0b7bc"),
    "Dolphins": ("008e97", "fc4c02"),
    "Eagles": ("004c33", "000000"),
    "Falcons": ("a71930", "000000"),
    "Giants": ("003c7f", "c9243f"),
    "Jaguars": ("007487", "d7a22a"),
    "Jets (New York)": ("115740", "ffffff"),
    "Lions": ("0076b6", "bbbbbb"),
    "Packers": ("204e32", "ffb612"),
    "Panthers (Caroline)": ("0085ca", "000000"),
    "Patriots": ("002a5c", "c60c30"),
    "Raiders": ("a5acaf", "000000"),
    "Rams": ("003594", "ffd100"),
    "Ravens": ("2b025b", "9e7c0c"),
    "Saints": ("d3bc8d", "000000"),
    "Seahawks": ("002a5c", "69be28"),
    "Steelers": ("ffb612", "000000"),
    "Texans": ("00133f", "eb0028"),
    "Titans": ("4495d2", "001532"),
    "Vikings": ("4f2683", "ffc62f"),
}

WHITE = "white"  # a bulb's real white LEDs
NO_COLOR = "Aucune"

# What can be picked for a team, as (hue, saturation out of 1000).
PICKS = {
    "Rouge": (0, 1000),
    "Orange": (18, 1000),
    "Orange doré": (32, 1000),
    "Or": (42, 900),
    "Jaune": (55, 1000),
    "Vert lime": (90, 1000),
    "Vert": (120, 1000),
    "Vert émeraude": (155, 1000),
    "Turquoise": (182, 1000),
    "Bleu pâle": (203, 700),
    "Bleu royal": (222, 1000),
    "Bleu": (240, 1000),
    "Mauve": (270, 1000),
    "Rose": (320, 1000),
    "Blanc": WHITE,
}


def hue_gap(one: int, other: int) -> int:
    """Return how far apart two hues are around the wheel."""
    gap = abs(one - other) % 360
    return min(gap, 360 - gap)


def name_of(color) -> str:
    """Return the closest pick to a colour."""
    if color == WHITE:
        return "Blanc"
    vivid = {name: pick for name, pick in PICKS.items() if pick != WHITE}
    return min(vivid, key=lambda name: hue_gap(vivid[name][0], color[0]))
