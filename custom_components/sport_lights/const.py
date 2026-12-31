"""Constants and team catalogue."""

DOMAIN = "sport_lights"

CONF_LIGHTS = "lights"
CONF_PHONE = "phone"
CONF_OPPONENT_LIGHTS = "opponent_lights"
CONF_TEAMS = "teams"
CONF_FIELD_GOALS = "field_goals"
CONF_STOP_AFTER = "stop_after"

NO_TEAM = "Aucun"
DEFAULT_TEAMS = ["Canadiens", "Bengals"]

EFFECT_TEAM = "Équipe"
EFFECT_GOAL_LIGHT = "Lumière de but"
EFFECT_PARTY = "Party"
EFFECT_CALM = "Tranquille"
EFFECTS = [EFFECT_TEAM, EFFECT_GOAL_LIGHT, EFFECT_PARTY, EFFECT_CALM]

AMBIENCE_NONE = "Aucune"
AMBIENCE_OWN = "Mon équipe"
AMBIENCE_BOTH = "Les deux équipes"
AMBIENCES = [AMBIENCE_NONE, AMBIENCE_OWN, AMBIENCE_BOTH]

DEFAULT_FADE_SPEED = 10

FLASH_SECONDS = 10
DEFAULT_DELAY = 45
MAX_DELAY = 180
CALIBRATION_MARGIN = 10

# name shown -> ESPN abbreviation
NHL = {
    "Avalanche": "COL",
    "Blackhawks": "CHI",
    "Blue Jackets": "CBJ",
    "Blues": "STL",
    "Bruins": "BOS",
    "Canadiens": "MTL",
    "Canucks": "VAN",
    "Capitals": "WSH",
    "Devils": "NJ",
    "Ducks": "ANA",
    "Flames": "CGY",
    "Flyers": "PHI",
    "Golden Knights": "VGK",
    "Hurricanes": "CAR",
    "Islanders": "NYI",
    "Jets (Winnipeg)": "WPG",
    "Kings": "LA",
    "Kraken": "SEA",
    "Lightning": "TB",
    "Mammoth": "UTAH",
    "Maple Leafs": "TOR",
    "Oilers": "EDM",
    "Panthers (Floride)": "FLA",
    "Penguins": "PIT",
    "Predators": "NSH",
    "Rangers": "NYR",
    "Red Wings": "DET",
    "Sabres": "BUF",
    "Senators": "OTT",
    "Sharks": "SJ",
    "Stars": "DAL",
    "Wild": "MIN",
}
NFL = {
    "49ers": "SF",
    "Bears": "CHI",
    "Bengals": "CIN",
    "Bills": "BUF",
    "Broncos": "DEN",
    "Browns": "CLE",
    "Buccaneers": "TB",
    "Cardinals": "ARI",
    "Chargers": "LAC",
    "Chiefs": "KC",
    "Colts": "IND",
    "Commanders": "WSH",
    "Cowboys": "DAL",
    "Dolphins": "MIA",
    "Eagles": "PHI",
    "Falcons": "ATL",
    "Giants": "NYG",
    "Jaguars": "JAX",
    "Jets (New York)": "NYJ",
    "Lions": "DET",
    "Packers": "GB",
    "Panthers (Caroline)": "CAR",
    "Patriots": "NE",
    "Raiders": "LV",
    "Rams": "LAR",
    "Ravens": "BAL",
    "Saints": "NO",
    "Seahawks": "SEA",
    "Steelers": "PIT",
    "Texans": "HOU",
    "Titans": "TEN",
    "Vikings": "MIN",
}

# name -> (sport path, league path, abbreviation)
TEAMS = {name: ("hockey", "nhl", abbr) for name, abbr in NHL.items()} | {
    name: ("football", "nfl", abbr) for name, abbr in NFL.items()
}

# Other spellings ESPN uses for a team, even between two of its own pages.
ALIASES = {
    "UTA": "UTAH",
    "LAK": "LA",
    "NJD": "NJ",
    "SJS": "SJ",
    "TBL": "TB",
    "WAS": "WSH",
    "JAC": "JAX",
}
