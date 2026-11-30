"""Last watered/fed, Needs watering, settling, automatic logging, and daily light."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.const import ATTR_ENTITY_ID, CONF_URL, EntityCategory
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.plantasaurus.const import (
    CONF_API_TOKEN,
    CONF_IRRIGATION_LOGGING,
    CONF_MOISTURE_LOGGING,
    DOMAIN,
)
from custom_components.plantasaurus.light import (
    LUX_TO_PPFD,
    DayLight,
    SpotLight,
    advance,
)
from custom_components.plantasaurus.models import Snapshot
from custom_components.plantasaurus.status import dli_bounds

from .common import FIXTURE, SERVER_ID, TOKEN, URL, refresh, setup_entry
from .test_sensor import _make_device

if TYPE_CHECKING:
    from unittest.mock import AsyncMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
SILL = "living_room_windowsill"
BED = "back_garden_flowerbed"
SHELF = "living_room_shelf"


@pytest.fixture(autouse=True)
def _frozen(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


def _iso(when: datetime) -> str:
    return when.isoformat().replace("+00:00", "Z")


def _spot(snapshot: dict[str, Any], spot_id: int) -> dict[str, Any]:
    return next(s for s in snapshot["spots"] if s["id"] == spot_id)


def _link_monitor(
    hass: HomeAssistant, snapshot: dict[str, Any], sensors: dict[str, str]
) -> dict[str, str]:
    """Make MONITOR_DEVICE (the windowsill's plant monitor) a real device."""
    device_id, entities = _make_device(hass, "flower_care", sensors)
    text = json.dumps(snapshot).replace("MONITOR_DEVICE", device_id)
    snapshot.clear()
    snapshot.update(json.loads(text))
    return entities


# ---- last watered / fed ------------------------------------------------------------


async def test_last_events_from_snapshot(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
) -> None:
    _spot(snapshot, 1)["last_events"] = {
        "watered": "2026-11-28T08:00:00Z",
        "fed": None,
    }
    await setup_entry(hass, config_entry)
    assert hass.states.get(f"sensor.{SILL}_last_watered").state == (
        "2026-11-28T08:00:00+00:00"
    )
    assert hass.states.get(f"sensor.{SILL}_last_fed").state == "unknown"


async def test_logging_updates_last_event_before_the_next_poll(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
) -> None:
    await setup_entry(hass, config_entry)
    mock_api["log_spot_event"].return_value = [
        {"id": 9, "instance_id": 12, "occurred_at": _iso(NOW)}
    ]
    await hass.services.async_call(
        "button",
        "press",
        {ATTR_ENTITY_ID: f"button.{SILL}_log_fed"},
        blocking=True,
    )
    assert mock_api["log_spot_event"].await_args.args == (1, "fed")
    assert hass.states.get(f"sensor.{SILL}_last_fed").state == NOW.isoformat()

    # a server without last_events (0.2.0) can't contradict it: kept after a poll
    await refresh(hass, config_entry)
    assert hass.states.get(f"sensor.{SILL}_last_fed").state == NOW.isoformat()

    # a server with last_events, polled after the event, wins (it may have been
    # deleted there)
    for spot in snapshot["spots"]:
        spot["last_events"] = {}
    snapshot["generated_at"] = _iso(NOW + timedelta(minutes=1))
    await refresh(hass, config_entry)
    assert hass.states.get(f"sensor.{SILL}_last_fed").state == "unknown"


async def test_empty_spot_logs_nothing_locally(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["log_spot_event"].return_value = []
    await hass.services.async_call(
        "button",
        "press",
        {ATTR_ENTITY_ID: f"button.{SHELF}_log_watered"},
        blocking=True,
    )
    assert hass.states.get(f"sensor.{SHELF}_last_watered").state == "unknown"


# ---- needs watering ------------------------------------------------------------------


async def test_needs_watering_from_soil_moisture(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
) -> None:
    sensors = _link_monitor(hass, snapshot, {"moisture": "moisture"})
    hass.states.async_set(sensors["moisture"], "45")
    await setup_entry(hass, config_entry)
    needs = hass.states.get(f"binary_sensor.{SILL}_needs_watering")
    assert needs.state == "off"
    assert needs.attributes["method"] == "soil_moisture"
    assert needs.attributes["soil_moisture_min"] == 30

    hass.states.async_set(sensors["moisture"], "25")
    await hass.async_block_till_done()
    assert hass.states.get(f"binary_sensor.{SILL}_needs_watering").state == "on"


async def test_needs_watering_on_a_schedule(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    # no moisture sensor on the windowsill: the indoor default of 7 days applies
    _spot(snapshot, 1)["last_events"] = {"watered": _iso(NOW - timedelta(days=6))}
    await setup_entry(hass, config_entry)
    entity_id = f"binary_sensor.{SILL}_needs_watering"
    needs = hass.states.get(entity_id)
    assert needs.state == "off"
    assert needs.attributes["method"] == "schedule"
    assert needs.attributes["watering_interval_days"] == 7
    assert needs.attributes["next_watering"] == NOW + timedelta(days=1)

    # turns on by itself when the interval passes
    freezer.tick(timedelta(days=1, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "on"

    # a shorter or longer interval re-evaluates straight away
    await hass.services.async_call(
        "number",
        "set_value",
        {ATTR_ENTITY_ID: f"number.{SILL}_watering_interval", "value": 10},
        blocking=True,
    )
    assert hass.states.get(entity_id).state == "off"


async def test_needs_watering_unknown_without_data(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    # indoor, but never watered (or the server doesn't say)
    assert hass.states.get(f"binary_sensor.{SILL}_needs_watering").state == "unknown"
    # outdoor spots have no schedule unless one is set
    assert hass.states.get(f"number.{BED}_watering_interval").state == "0"
    assert hass.states.get(f"binary_sensor.{BED}_needs_watering").state == "unknown"


# ---- settling after watering ---------------------------------------------------------


async def test_high_moisture_after_watering_is_settling(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    sensors = _link_monitor(hass, snapshot, {"moisture": "moisture"})
    hass.states.async_set(sensors["moisture"], "75")  # range is 30-60
    _spot(snapshot, 1)["last_events"] = {"watered": _iso(NOW - timedelta(hours=2))}
    await setup_entry(hass, config_entry)
    status = f"sensor.{SILL}_soil_moisture_status"
    assert hass.states.get(status).state == "settling"
    problem = hass.states.get(f"binary_sensor.{SILL}_problem")
    assert problem.state == "off"
    assert problem.attributes["soil_moisture_status"] == "settling"

    # 24 hours after watering it's a problem again
    freezer.tick(timedelta(hours=22, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(status).state == "high"
    assert hass.states.get(f"binary_sensor.{SILL}_problem").state == "on"


# ---- automatic logging ---------------------------------------------------------------


async def test_irrigation_run_logs_watered(
    hass: HomeAssistant,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    other = MockConfigEntry(domain="test")
    other.add_to_hass(hass)
    zone = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("test", "zone")}, name="Zone"
    )
    ent_reg = er.async_get(hass)
    valve = ent_reg.async_get_or_create(
        "switch", "test", "zone_valve", device_id=zone.id, config_entry=other
    ).entity_id
    lock = ent_reg.async_get_or_create(
        "switch",
        "test",
        "zone_lock",
        device_id=zone.id,
        config_entry=other,
        entity_category=EntityCategory.CONFIG,
    ).entity_id
    bed = _spot(snapshot, 2)
    bed["irrigation_zone"] = {**bed["irrigation_zone"], "device_id": zone.id}
    bed["irrigation_zone"]["problem"] = None
    hass.states.async_set(valve, "off")
    entry = _entry({CONF_IRRIGATION_LOGGING: True})
    await setup_entry(hass, entry)

    # a 10 second blip isn't watering, and settings switches are ignored
    hass.states.async_set(valve, "on")
    freezer.tick(timedelta(seconds=10))
    hass.states.async_set(valve, "off")
    hass.states.async_set(lock, "on")
    freezer.tick(timedelta(minutes=10))
    hass.states.async_set(lock, "off")
    await hass.async_block_till_done()
    mock_api["log_spot_event"].assert_not_awaited()

    mock_api["log_spot_event"].return_value = [{"id": 1, "occurred_at": _iso(NOW)}]
    hass.states.async_set(valve, "on")
    freezer.tick(timedelta(minutes=12))
    hass.states.async_set(valve, "off")
    await hass.async_block_till_done()
    mock_api["log_spot_event"].assert_awaited_once()
    call = mock_api["log_spot_event"].await_args
    assert call.args == (2, "watered")
    assert call.kwargs["notes"].startswith("Irrigation run of 12 min")
    assert call.kwargs["data"]["duration_seconds"] == 720


async def test_irrigation_logging_is_off_by_default(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    assert loaded_entry.options.get(CONF_IRRIGATION_LOGGING) is None
    # nothing to watch: setting up didn't log anything
    mock_api["log_spot_event"].assert_not_awaited()


async def test_moisture_rise_logs_watered_once(
    hass: HomeAssistant,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    sensors = _link_monitor(hass, snapshot, {"moisture": "moisture"})
    hass.states.async_set(sensors["moisture"], "30")
    entry = _entry({CONF_MOISTURE_LOGGING: True})
    await setup_entry(hass, entry)
    mock_api["log_spot_event"].return_value = [{"id": 1, "occurred_at": _iso(NOW)}]

    for value in ("28", "26", "31"):  # drying and noise: below the 10 point rise
        freezer.tick(timedelta(minutes=30))
        hass.states.async_set(sensors["moisture"], value)
    await hass.async_block_till_done()
    mock_api["log_spot_event"].assert_not_awaited()

    freezer.tick(timedelta(minutes=30))
    hass.states.async_set(sensors["moisture"], "44")
    await hass.async_block_till_done()
    mock_api["log_spot_event"].assert_awaited_once()
    call = mock_api["log_spot_event"].await_args
    assert call.args == (1, "watered")
    assert call.kwargs["data"]["from"] == 26
    assert call.kwargs["notes"] == "Soil moisture rose from 26% to 44%"

    # the soil keeps soaking up water: still the same watering
    freezer.tick(timedelta(minutes=30))
    hass.states.async_set(sensors["moisture"], "50")
    await hass.async_block_till_done()
    assert mock_api["log_spot_event"].await_count == 1


async def test_moisture_rise_skips_a_watering_already_logged(
    hass: HomeAssistant,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    sensors = _link_monitor(hass, snapshot, {"moisture": "moisture"})
    hass.states.async_set(sensors["moisture"], "25")
    entry = _entry({CONF_MOISTURE_LOGGING: True})
    await setup_entry(hass, entry)
    freezer.tick(timedelta(minutes=5))
    hass.states.async_set(sensors["moisture"], "24")
    # the user presses Log watered, then the sensor sees the rise
    mock_api["log_spot_event"].return_value = [
        {"id": 1, "occurred_at": _iso(NOW + timedelta(minutes=10))}
    ]
    freezer.tick(timedelta(minutes=5))
    await hass.services.async_call(
        "button",
        "press",
        {ATTR_ENTITY_ID: f"button.{SILL}_log_watered"},
        blocking=True,
    )
    freezer.tick(timedelta(minutes=20))
    hass.states.async_set(sensors["moisture"], "45")
    await hass.async_block_till_done()
    assert mock_api["log_spot_event"].await_count == 1  # just the button


def _entry(options: dict[str, Any]) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERVER_ID,
        data={CONF_URL: URL, CONF_API_TOKEN: TOKEN},
        options=options,
    )


# ---- daily light integral -----------------------------------------------------------


def test_advance_integrates_and_rolls_over_at_midnight() -> None:
    midnight = dt_util.start_of_local_day(dt_util.as_local(NOW).date())
    state = SpotLight(entity_id="sensor.lux")
    advance(state, dt_util.as_utc(midnight))  # starts at midnight: nothing missing
    assert state.today is not None
    assert state.today.missing == 0
    state.lux = 10_000
    # an hour at 10,000 lux, in 5 minute steps
    for minute in range(5, 65, 5):
        advance(state, dt_util.as_utc(midnight + timedelta(minutes=minute)))
    expected = 10_000 * LUX_TO_PPFD * 3600 / 1_000_000
    assert state.today.total == pytest.approx(expected)
    assert state.today.complete

    # HA off for the rest of the day and past midnight: counted as missing
    advance(state, dt_util.as_utc(midnight + timedelta(days=1, hours=1)))
    assert state.yesterday is not None
    assert state.yesterday.total == pytest.approx(expected)
    assert not state.yesterday.complete
    assert state.today.missing == 3600


def test_dli_bounds_intersect_plant_ranges() -> None:
    data = json.loads(json.dumps(FIXTURE))
    plants = {p["id"]: p for p in data["plants"]}
    plants[3]["ranges"]["light_mmol"] = {"min": 2500, "max": 6000}  # monstera
    plants[5]["ranges"]["light_mmol"] = {"min": 1500, "max": 4000}  # fern
    snapshot = Snapshot.parse(data)
    bounds = dli_bounds(snapshot.spots[1], snapshot.plants)
    assert (bounds.min, bounds.max) == (9.0, 14.4)
    assert bounds.min_limited_by == (3,)
    assert bounds.max_limited_by == (5,)
    assert not bounds.conflict


async def test_light_status_uses_yesterday(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
) -> None:
    plant = next(p for p in snapshot["plants"] if p["id"] == 5)
    plant["ranges"]["light_mmol"] = {"min": 1500, "max": 4000}  # 5.4-14.4 DLI
    sensors = _link_monitor(hass, snapshot, {"lux": "illuminance"})
    hass.states.async_set(sensors["lux"], "0")  # evening
    await setup_entry(hass, config_entry)
    status = f"sensor.{SILL}_light_status"
    # no complete day yet
    assert hass.states.get(status).state == "unknown"
    assert hass.states.get(f"sensor.{SILL}_daily_light_integral").state == "0.0"

    light = config_entry.runtime_data.light
    yesterday = (dt_util.as_local(NOW).date() - timedelta(days=1)).isoformat()
    light.spots[1].yesterday = DayLight(day=yesterday, total=3.2)
    hass.states.async_set(sensors["lux"], "5")
    await hass.async_block_till_done()
    state = hass.states.get(status)
    assert state.state == "low"
    assert state.attributes["yesterday"] == 3.2
    assert state.attributes["min"] == 5.4
    problem = hass.states.get(f"binary_sensor.{SILL}_problem")
    assert problem.attributes["light_status"] == "low"

    # a day with gaps isn't judged
    light.spots[1].yesterday = DayLight(day=yesterday, total=3.2, missing=4 * 3600)
    hass.states.async_set(sensors["lux"], "6")
    await hass.async_block_till_done()
    assert hass.states.get(status).state == "unknown"


async def test_light_totals_survive_a_restart(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    sensors = _link_monitor(hass, snapshot, {"lux": "illuminance"})
    hass.states.async_set(sensors["lux"], "20000")
    await setup_entry(hass, config_entry)
    freezer.tick(timedelta(minutes=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    before = float(hass.states.get(f"sensor.{SILL}_daily_light_integral").state)
    assert before > 0

    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    after = float(hass.states.get(f"sensor.{SILL}_daily_light_integral").state)
    assert after >= before


def test_parse_server_0_3_last_events() -> None:
    # as sent by Plantasaurus 0.3.0: every care type, microseconds, null for never
    data = json.loads(json.dumps(FIXTURE))
    data["spots"][0]["last_events"] = {
        "watered": "2026-11-30T09:54:54.246848Z",
        "fed": "2026-11-01T12:54:54.257800Z",
        "pruned": None,
        "pest_disease": None,
        "treated": None,
        "flowered": None,
        "fruited": None,
        "harvested": None,
        "note": None,
    }
    spot = Snapshot.parse(data).spots[data["spots"][0]["id"]]
    assert spot.last_events_known
    assert spot.last_events == {
        "watered": datetime(2026, 11, 30, 9, 54, 54, 246848, tzinfo=UTC),
        "fed": datetime(2026, 11, 1, 12, 54, 54, 257800, tzinfo=UTC),
    }
