"""Constants and team catalogue."""

DOMAIN = "sport_lights"

CONF_LIGHTS = "lights"
CONF_PHONE = "phone"
CONF_OPPONENT_LIGHTS = "opponent_lights"
CONF_FIELD_GOALS = "field_goals"

NO_GAME = "Aucun"
NEUTRAL = "Neutre"
# Picked by themselves when they play.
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
DEFAULT_INTENSITY = 50  # percent, for the ambience

# What one lamp shows during the ambience: who (0 mine, 1 opponent) and what.
ROLE_AUTO = "Automatique"
ROLE_NONE = "Pas d'ambiance"
FADES = {"Mon équipe : fondu": 0, "Adversaire : fondu": 1}
FIXED = {
    "Mon équipe : couleur 1": (0, 0),
    "Mon équipe : couleur 2": (0, 1),
    "Mon équipe : couleur 3": (0, 2),
    "Adversaire : couleur 1": (1, 0),
    "Adversaire : couleur 2": (1, 1),
    "Adversaire : couleur 3": (1, 2),
}
ROLE_WHITE = "Blanc"

FLASH_SECONDS = 10
PENALTY_SECONDS = {"football": 8, "hockey": 15}
DEFAULT_DELAY = 60  # seconds the TV is behind the arena
MAX_DELAY = 300
DEFAULT_MARGIN = 5  # calibration is a person pressing a button
MAX_MARGIN = 60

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

SPORTS = {"nfl": "football", "nhl": "hockey"}
# (league, abbreviation) -> name
TEAMS = {("nhl", abbr): name for name, abbr in NHL.items()} | {
    ("nfl", abbr): name for name, abbr in NFL.items()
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
