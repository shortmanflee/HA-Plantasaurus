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

DEFAULT_SCAN_INTERVAL = 5  # minutes
DEFAULT_INCLUDE_ARCHIVED = False
DEFAULT_SUGGEST_AREA = True
# An area labelled "Area GF-02" has the technical name GF-02 (see naming.py).
DEFAULT_AREA_LABEL_PREFIX = "Area"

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
