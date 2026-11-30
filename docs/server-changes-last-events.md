# Plantasaurus server change: latest care events per spot in the HA snapshot

## Context

The Home Assistant integration now has **Last watered** and **Last fed** sensors for each spot, plus a **Needs watering** binary sensor. For spots without a soil moisture sensor, Needs watering turns on once a set number of days has passed since the spot was last watered. All three need to know when each spot last had a given event. Today the integration can't find that out:

- Events are stored per instance (`InstanceEvent`).
- `GET /events` can filter by instance and type, but not by spot, and it pages. Working out "latest per spot" from it would take one call per instance, on every poll.

The integration already reads `last_events` from the snapshot if it's there, and copes when it isn't (server 0.2.0). So this change only adds data, and `api_version` stays at 1.

This is the **server side only**. Do not build anything HA-side.

## Task: `last_events` on each snapshot spot

In `GET /api/v1/homeassistant/snapshot`, add one field to every item of `spots`:

```jsonc
{
  "id": 7,
  "name": "Windowsill",
  // ...existing SnapshotSpot fields...
  "last_events": {
    "watered": "2026-11-28T08:00:00Z",
    "fed": "2026-11-01T09:30:00Z",
    "pruned": null,
    "pest_disease": null,
    "treated": null,
    "flowered": null,
    "fruited": null,
    "harvested": null,
    "note": null
  }
}
```

Rules:
- **Keys**: every care event type a user can log, which is `EventType` minus `SYSTEM_EVENT_TYPES` minus `photo`. Always send every key, using `null` for "never". The integration takes the presence of `last_events` to mean that the server supports the field. A missing key reads as "never".
- **Value**: the latest `occurred_at` among events of that type on the instances that are **currently active in this spot**. These are the same instances that make up `occupants`. An empty spot has all `null`s.
- Events from before an instance moved here still count. "Last watered" means the last time any plant now in the spot was watered. That's simple, and it matches what the user sees on each plant's timeline.
- ISO 8601 UTC, as elsewhere.
- Archived spots included with `include_archived=true` get the field too.

### Performance

Use **one** grouped query, so the snapshot keeps a fixed number of queries:

```python
select(InstanceEvent.instance_id, InstanceEvent.event_type, func.max(InstanceEvent.occurred_at))
.where(InstanceEvent.instance_id.in_(active_instance_ids_in_spots))
.where(InstanceEvent.event_type.in_(care_types))
.group_by(InstanceEvent.instance_id, InstanceEvent.event_type)
```

Then fold the rows into each spot using the `instance -> current_spot_id` map that `build_snapshot` already builds. `instance_events` already has indexes on `instance_id`, `event_type` and `occurred_at`. Extend the existing query-count test so it still passes with events present.

### Schema

- Add `last_events: dict[str, datetime | None]` to `SnapshotSpot` in `schemas/snapshot.py`, with a `Field(description=...)`. A model with one field per care type also works if you prefer: the JSON is the same.
- Regenerate the frontend types: `cd backend && uv run python scripts/export_openapi.py ../frontend/openapi.json && cd ../frontend && npm run gen:api`.
- If the snapshot MCP tool describes its payload, mention the new field there.

### Version

Bump the server to **0.3.0**. The integration's README says that Last watered and Last fed need 0.3.0. The integration's minimum version stays 0.2.0.

## Tests to add

In `backend/tests/test_ha_snapshot.py`:
- A spot with two instances, where one was watered yesterday and the other an hour ago. `watered` is the later time, and `fed` is `null`.
- Events on a retired instance, or one that moved to another spot, don't count for this spot. Events from before an instance moved *into* this spot do count.
- System event types (`moved`, `planted`, …) and `photo` aren't keys.
- An empty spot has every key, all `null`.
- The query count doesn't grow with the number of spots or events.

## Out of scope

- Any HA-side code.
- Per-instance last events. The integration only shows spots.
- Storing watering intervals on the server. The integration keeps them in Home Assistant for now.

## Please report back

1. A real snapshot excerpt showing `last_events` for one spot.
2. The new server version.
3. Anything that differs from the above.
