# Plantasaurus server changes for the Home Assistant integration

## Context

A new Home Assistant custom integration (separate repo, `HA-Plantasaurus`, domain `plantasaurus`) will poll this server with an API token (`Authorization: Bearer pts_…`) and turn it into HA devices:

- a **hub** device for the server
- a **Plants** device with one sensor per master `Plant`
- one device per **Spot**, listing the plants in it and comparing the spot's linked plant monitor and humidity monitor readings against the spot's tolerable ranges, live inside HA
- buttons and a service that **log care events** (e.g. "watered") for every plant in a spot

Today that would take many calls on every poll (`/locations/tree`, plus `/spots/{id}/ranges` for each spot, plus `/plants`, plus `/homeassistant/issues`), and logging "watered" for a spot would take one `POST /events` per instance. This work adds three small server features so the integration can do its job in one read call and one write call.

This is the **server side only**. Do not build anything HA-side.

## Conventions to follow (from this repo)

- Reuse what already exists rather than re-querying from scratch:
  - `services/ranges.py`: `METRICS`, `intersect()`, `current_plants()`, `spot_ranges()`
  - `api/v1/locations.py::location_tree`: how it batch-loads active instances by spot
  - `services/homeassistant.py::list_issues()`
  - `models/location.py`: the `irrigation_zone` / `plant_monitor` / `humidity_monitor` `device_ref` properties
  - `models/enums.py::SYSTEM_EVENT_TYPES` and the `_ACTION_HINT` message in `api/v1/events.py`
- Response schemas subclass `ResponseModel` / `ORMModel` from `schemas/common.py`.
- After changing API schemas, regenerate the frontend types: `cd backend && uv run python scripts/export_openapi.py ../frontend/openapi.json && cd ../frontend && npm run gen:api`.
- Every resource has matching MCP tools (`app/mcp_server/server.py`, which calls the REST API through `backend.py`). Add MCP tools for the new spot-events endpoint and the snapshot, following the existing patterns and tags.
- Update the `README.md` API list and the Home Assistant section.
- Tests use the fixtures in `backend/tests/conftest.py` (`client`, `garden`). `test_homeassistant.py` has a `FakeHA` and `respx` setup for device assignment.
- Run `uv run pytest` and `npm run typecheck`. Both must pass.

## Task 1: Stable server id

The integration needs an id that stays the same for the life of a server, to use as the HA config entry's `unique_id` (so the same server can't be added twice) and as the prefix of every device and entity id.

- Add `resolve_server_id(settings)` in `app/config.py`, modelled on `resolve_secret_key()`:
  - Use `PLANTASAURUS_SERVER_ID` if set.
  - Otherwise read `DATA_DIR/.server_id`.
  - If that file doesn't exist, create it with `uuid.uuid4().hex`.
- Resolve it once at startup and keep it on `app.state` (or cache it).
- The server id must **not** go into backups, and a restore must not change it. Check `services/backup.py` to confirm this.
- Add `server_id` and `version` (from `app.__version__`) to the response of an **authenticated** endpoint, namely the snapshot below. Do not add it to the unauthenticated `/health`.

## Task 2: `GET /api/v1/homeassistant/snapshot`

One authenticated read (any user, `CurrentUser`) that returns everything the integration shows. Put it in `api/v1/homeassistant.py`. Put the assembly logic in a service function, e.g. `services/homeassistant.py::build_snapshot(db, include_archived)`, so the MCP tool and the tests can call it.

The response must stay fast with dozens of spots and hundreds of instances:
- Load active instances, plants and spots with a fixed number of queries.
- **Don't** call `spot_ranges()` once per spot, because `current_plants()` queries per spot. Add a batch helper in `ranges.py`, e.g. `ranges_for_spots(spots, plants_by_spot) -> dict[spot_id, SpotRanges]`, that reuses `intersect()` and `METRICS`.
- Refactor `spot_ranges()` to use it if that's clean.

Query param: `include_archived: bool = False`, which skips archived spots, the same as `/locations/tree`.

### Response contract

The HA integration will be written against this shape. Field names matter. Extra fields are fine. Tell me about any deviation.

```jsonc
{
  "api_version": 1,                      // bump only on breaking changes to this payload
  "server": { "id": "3f2a…", "version": "0.2.0" },
  "generated_at": "2026-11-29T10:00:00Z",

  "areas": [
    {
      "id": 1, "name": "Living Room", "environment": "indoor", "sort_order": 0,
      "humidity_monitor": { "device_id": "abc", "name": "…", "area_name": "…", "problem": null, "missing_since": null } // HADeviceRef | null
    }
  ],

  "spots": [
    {
      // the SpotRead fields: id, area_id, name, spot_type, aspect, sun_exposure, near_window, near_heat_source,
      // near_draught, humidity_level, is_container, container_size, soil_type, notes, sort_order, archived,
      // irrigation_zone_device_id, plant_monitor_device_id, irrigation_zone, plant_monitor, humidity_monitor
      "id": 7, "area_id": 1, "name": "Windowsill", "archived": false,
      "plant_monitor_device_id": "mon1",
      "plant_monitor": { "device_id": "mon1", "name": "Flower Care 1", "area_name": "Living Room", "problem": null, "missing_since": null },
      "irrigation_zone": null,
      "humidity_monitor": { "...": "inherited from area" },

      "occupants": [
        {
          "instance_id": 12, "plant_id": 3, "plant_name": "Monstera deliciosa", "nickname": "Monty",
          "quantity": 1, "position_id": 4, "position_label": "2"
        }
      ],
      "ranges": {                          // SpotRanges without spot_id
        "plant_count": 2,
        "metrics": [
          { "metric": "soil_moisture", "label": "Soil moisture", "unit": "%", "min": 20, "max": 60,
            "conflict": false, "min_limited_by": [3], "max_limited_by": [5], "source": "plant_monitor" }
          // one entry each for temperature, soil_moisture, soil_ec, air_humidity
          // the per-plant "plants" list and the "sensor" ref may be left out here (the spot already carries the device refs)
        ]
      }
    }
  ],

  "plants": [                              // EVERY master plant, including ones with no active instances
    {
      "id": 3, "common_name": "Monstera deliciosa", "scientific_name": "…", "cultivar": null, "category": "…",
      "openplantbook_pid": "monstera deliciosa", "image_media_id": 9,
      "sun_preference": null, "water_needs": null,
      "ranges": {                          // straight from the Plant columns
        "temperature": { "min": 12, "max": 32 },
        "soil_moisture": { "min": 15, "max": 60 },
        "soil_ec": { "min": 350, "max": 2000 },
        "air_humidity": { "min": 30, "max": 80 },
        "light_lux": { "min": 1500, "max": 30000 },
        "light_mmol": { "min": null, "max": null }
      },
      "active_instance_count": 2,          // sum of quantity, or instance count? -> see note
      "spot_ids": [7, 9]                   // spots where it currently has active instances
    }
  ],

  "issues": [ /* exactly the HAIssue items from list_issues() */ ]
}
```

Notes:
- `active_instance_count`: use the **sum of `quantity`** across active instances (that's what "how many of this plant I have" means). If you also want the plain row count, add it as `active_instance_rows`.
- `occupants` lists **active** instances whose `current_spot_id` is this spot, sorted by plant name and then instance id. `position_label` comes from `Position.label`, and is null when there's no position.
- You may extend `OccupantSummary` with `quantity` and `position_label` so `/locations/tree` gains them too. That change only adds fields, so it's fine.
- Metric keys in `plants[].ranges` must use the same names as `ranges.METRICS` (`temperature`, `soil_moisture`, `soil_ec`, `air_humidity`), plus the light keys.
- Datetimes are ISO 8601 UTC, as elsewhere in the API.

Define proper Pydantic response models (`HASnapshot`, `SnapshotSpot`, `SnapshotPlant`, …) so the OpenAPI spec documents the payload.

## Task 3: `POST /api/v1/spots/{spot_id}/events`

Logs one care event for **each active instance currently in the spot**, in a single transaction. HA will call this from a "Log watered" button, or from an automation when an irrigation zone finishes.

Put it in `api/v1/locations.py` (or `events.py`, whichever fits better), tag it `events`, and use `CurrentUser`.

Request body (new schema `SpotEventCreate`):
```json
{ "event_type": "watered", "occurred_at": null, "notes": "Irrigation: Front Lawn Zone", "data": {} }
```
Rules, matching `create_event` in `api/v1/events.py`:
- `event_type` in `SYSTEM_EVENT_TYPES` → 422 with the same hint style.
- `occurred_at` defaults to now. A time in the future → 422. Convert with `as_utc`.
- `user_id` is the calling user.
- Unknown spot → 404 (`get_or_404`).
- Archived spot → still allowed.
- A spot with no active instances → **200 with an empty list** (not an error), so automations don't fail on empty beds.

Response: `200`/`201` with `list[EventRead]`, the events created.

Optional, only if it's trivial: `instance_ids: list[int] | None` to limit the call to a subset. Each id must be an active instance in that spot, otherwise 422.

Add an MCP tool, e.g. `log_spot_event(spot_id, event_type, notes, occurred_at)`.

## Tests to add

In `backend/tests/test_homeassistant.py`, or a new `test_ha_snapshot.py`:
- The snapshot shape, using the `garden` fixture plus a couple of instances: the right occupants per spot, `ranges` matching `/spots/{id}/ranges` for the same spot, plants with no instances still listed with `active_instance_count: 0`, archived spots excluded by default and included with the flag, and `issues` populated when an assigned device is missing (reuse `FakeHA`).
- **Query count**: assert the snapshot runs a bounded number of SQL statements that doesn't grow with the number of spots (e.g. count them with a SQLAlchemy `before_cursor_execute` listener for 2 spots and then 10 spots).
- Server id: created on first start, the same across app restarts with the same `DATA_DIR`, the env override wins, and a backup then restore leaves it unchanged.
- Spot events: creates one event per active instance (retired and moved-away instances excluded), rejects system event types (422), rejects future `occurred_at` (422), returns an empty list for an empty spot, returns 404 for an unknown spot, and records the calling user.
- Works with a Bearer API token as well as a session cookie.

## Out of scope

- Any HA-side code.
- Webhooks or push notifications to HA (may come later).
- Changing the existing HA device sync, labels or persistent notification behaviour.
- Image serving. The integration will fetch `/media/{id}/thumb` with its token and proxy it itself.

## Please report back

1. The final snapshot JSON for the `garden` fixture with one or two instances (paste a real response), and any field that differs from the contract above.
2. The new server version number.
3. **Whether a backup restore keeps primary keys** (area, spot, plant and instance ids). The integration builds entity ids from them, so if a restore renumbers them, HA entities will be orphaned. A short answer from reading `services/backup.py` is enough. Don't change restore behaviour without asking.
4. Anything in the existing code that made one of these tasks awkward.
