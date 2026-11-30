"""Constants for the Plantasaurus integration."""

from logging import Logger, getLogger

LOGGER: Logger = getLogger(__package__)

DOMAIN = "plantasaurus"
ATTRIBUTION = "Data provided by Plantasaurus"

CONF_API_TOKEN = "api_token"  # noqa: S105 - config key, not a secret

# Options
CONF_SCAN_INTERVAL = "scan_interval"
CONF_INCLUDE_ARCHIVED = "include_archived"
CONF_SUGGEST_AREA = "suggest_area"
CONF_AREA_LABEL_PREFIX = "area_label_prefix"
CONF_SETTLE_HOURS = "settle_hours"
CONF_IRRIGATION_LOGGING = "irrigation_logging"
CONF_MOISTURE_LOGGING = "moisture_logging"
CONF_MOISTURE_RISE = "moisture_rise"

DEFAULT_SCAN_INTERVAL = 5  # minutes
DEFAULT_INCLUDE_ARCHIVED = False
DEFAULT_SUGGEST_AREA = True
# An area labelled "Area GF-02" has the technical name GF-02 (see naming.py).
DEFAULT_AREA_LABEL_PREFIX = "Area"
# Soil moisture above range this long after watering is "settling", not a problem.
DEFAULT_SETTLE_HOURS = 24
# Log "watered" when an irrigation zone's valve or switch finishes a run (off by
# default: it writes to the server).
DEFAULT_IRRIGATION_LOGGING = False
# Log "watered" for indoor spots when soil moisture jumps this many points.
DEFAULT_MOISTURE_LOGGING = False
DEFAULT_MOISTURE_RISE = 10

# Days between waterings before a spot without a usable moisture sensor needs water.
# Outdoor spots default to 0 (off) because rain waters them.
DEFAULT_WATERING_INTERVAL = 7
DEFAULT_WATERING_INTERVAL_OUTDOOR = 0

# What the server must offer: GET /homeassistant/snapshot arrived in 0.2.0.
MIN_SERVER_VERSION = "0.2.0"
SNAPSHOT_API_VERSION = 1

# Event types the server accepts on POST /spots/{id}/events. Lifecycle types are
# refused there, and "photo" is left out: a photo event without an image means nothing.
CARE_EVENT_TYPES = (
    "watered",
    "fed",
    "pruned",
    "pest_disease",
    "treated",
    "flowered",
    "fruited",
    "harvested",
    "note",
)

SERVICE_LOG_EVENT = "log_event"
