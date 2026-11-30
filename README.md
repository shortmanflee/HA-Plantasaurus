# Plantasaurus for Home Assistant

A Home Assistant integration for [Plantasaurus](https://github.com/shortmanflee/Plantasaurus), the self-hosted tracker for the plants in your house and garden.

It shows each of your Plantasaurus **spots** (a windowsill, a flowerbed) as a device in Home Assistant, with what grows there. It compares the readings from the spot's plant monitor and humidity sensor with the conditions its plants need. It can also record watering and other care in Plantasaurus, from a button or an automation.

## What you need

- Plantasaurus **0.2.0 or newer**, reachable from Home Assistant.
- An API token from Plantasaurus: **Settings → API tokens**. Events logged from Home Assistant are recorded as that token's user.
- Home Assistant 2026.6 or newer.

For the condition checks, link each spot to its plant monitor (and each area to its humidity sensor) in Plantasaurus first. See *Home Assistant devices* in the Plantasaurus README.

## Install

**HACS:** add `https://github.com/shortmanflee/HA-Plantasaurus` as a custom repository (type *Integration*), install **Plantasaurus**, and restart Home Assistant.

**Manually:** copy `custom_components/plantasaurus` into your Home Assistant `config/custom_components/` folder and restart.

Then go to **Settings → Devices & services → Add integration → Plantasaurus**, and enter the server address (for example `http://plantasaurus.local:8000`) and the API token.

## What you get

### Devices

| Device | What it is |
| --- | --- |
| **Plantasaurus** | The server. |
| **Plantasaurus plants** | One sensor for each plant in your Plantasaurus library, such as *Boston fern* or *Monstera (Thai Constellation)*. |
| One per **spot** | For example *Windowsill*, placed in the Home Assistant area named like its Plantasaurus area (*Living Room*). If you have no such area, Home Assistant creates it. |

Spot entities are named after their HA area and spot, for example `sensor.living_room_windowsill_plants`. See [Technical area names](#technical-area-names) to use short codes instead.

Spots and plants you add in Plantasaurus appear on the next refresh. Ones you delete are removed. Renaming a spot renames its device, and entity IDs stay the same, so history and dashboards keep working.

### Entities

**On the Plantasaurus device**

| Entity | State |
| --- | --- |
| Active plants | How many plants you have. Groups count by their quantity. |
| Device issues | How many linked devices Plantasaurus can no longer find. The `issues` attribute lists them. |
| Connected | Whether the last refresh worked. |
| Re-check linked devices | Button. Asks Plantasaurus to look for its linked devices in Home Assistant again. |

**One sensor and one photo per plant, on the Plantasaurus plants device**

The sensor's state is how many of that plant you have. Its attributes hold the names, care ranges (`temperature_range`, `soil_moisture_range`, …) and `spots`, the spots it grows in. Each spot entry links to that spot's Plants sensor.

The photo is an image entity showing the plant's cover photo from Plantasaurus, as a thumbnail up to 400px. Its state is when the photo last changed, and it's unknown while the plant has no photo. The `media_id` attribute is the photo's id in Plantasaurus.

**On each spot**

| Entity | State |
| --- | --- |
| Plants | How many plants are in the spot. The `occupants` attribute lists them, each with `name`, `quantity`, `position` and `plant_entity_id` (its plant sensor). The attributes also give the area, the spot's traits and the IDs of its linked devices. |
| Temperature status, Soil moisture status, Soil EC status, Air humidity status | `ok`, `low`, `high`, `no_sensor`, `no_range` or `conflict`. Soil moisture can also be `settling` (see below). Attributes: `current`, `min`, `max`, `unit`, `source_entity_id`, and `min_limited_by` / `max_limited_by` (the plant sensors that set each limit). |
| Light status | The same states, judged on **yesterday's** daily light integral. Unknown until a full day has been tracked. |
| Daily light integral | Light received today so far, in mol/(m²·d). Resets at midnight. The `yesterday` attribute holds the last full day. |
| Problem | On when any status, including light, is `low`, `high` or `conflict`. |
| Needs watering | On when the spot needs water. See [Watering and feeding](#watering-and-feeding). |
| Last watered, Last fed | When the spot's plants were last watered or fed, from the events stored in Plantasaurus. |
| Device issue | On when a device linked to the spot was deleted from Home Assistant or lost its label. |
| Log watered, Log fed | Buttons. Record a *watered* or *fed* event for every plant in the spot. |
| Photo | Image of the spot. Without a spot photo it shows the photo of the first plant in the spot that has one, and `plant_id` says which plant. Unknown when there's no photo at all. |
| Watering interval | Days between waterings, used when the spot has no usable moisture sensor. 0 turns the schedule off. Starts at 7 days, or 0 for outdoor spots because rain waters them. Kept in Home Assistant. |

### How the condition checks work

Plantasaurus works out each spot's **tolerable range** for each condition. That's the overlap of the care ranges of every plant living there: from the highest minimum up to the lowest maximum. The integration compares that range with the live reading:

- Temperature, soil moisture and soil EC come from the spot's **plant monitor**.
- Air humidity comes from the **humidity sensor of the spot's area**.

Within the linked device, it uses the sensor with the matching device class (`temperature`, `moisture`, `conductivity`, `humidity`). Temperatures in °F are converted. Statuses change **as soon as a reading changes**. Only the ranges wait for the next refresh.

| Status | Meaning |
| --- | --- |
| `ok` | Inside the range (the limits count as inside). |
| `low` / `high` | Below the minimum or above the maximum. |
| `no_sensor` | The spot has no linked device, or the device has no sensor for this condition. |
| `no_range` | No plant in the spot has a range for this condition (or the spot is empty). |
| `conflict` | The plants' ranges don't overlap, so no reading suits them all. |
| `settling` | Soil moisture is above the range, but the spot was watered recently (24 hours by default). Not a problem. |
| unknown | The sensor exists but has no reading right now. |

**Light** is different. A lux reading is low every evening, however much light the plant had that day. So the integration adds up the light through the day into a **daily light integral** (DLI), using the illuminance sensor on the plant monitor. Light status compares the last *complete* day with the range, so evenings never look dark. A day counts as complete when no more than an hour of it is missing (Home Assistant off, sensor unavailable). The totals are saved across restarts.

- PPFD is estimated as lux × 0.0185, which suits sunlight. Under LED grow lights the real figure differs.
- The DLI range comes from the plants' `light_mmol` limits (from OpenPlantbook), × 0.0036, the same as the community [plant integration](https://github.com/Olen/homeassistant-plant). The overlap across the spot's plants is used, like the other ranges.

Temperature, humidity, moisture and EC are checked live: a cool night inside the range is fine, and dipping below the minimum is a real problem. To ignore brief spikes, add a `for:` duration to automations on the Problem sensor.

## Watering and feeding

**Needs watering** is the sensor to build notifications on:

- If the spot has a soil moisture sensor with a reading and a minimum, it's on when moisture is below the minimum.
- Otherwise it's on once the spot's **Watering interval** has passed since it was last watered. The `next_watering` attribute says when.
- It's unknown when neither works: no reading and no interval, or no watering ever logged.

Its `method` attribute says which rule applied (`soil_moisture` or `schedule`).

**Last watered** and **Last fed** need Plantasaurus 0.3.0 or newer, which reports the latest event per spot. With an older server they show only what this integration logged since Home Assistant started. Events you log from Home Assistant show straight away, without waiting for the next refresh.

Watering can also be logged automatically. Both options are off by default because they write to Plantasaurus:

- **From irrigation zones**: when the valve or switch of a spot's irrigation zone device finishes a run of at least 30 seconds, *watered* is logged for every spot on that zone. Switches marked as settings (a child lock, say) are ignored.
- **From soil moisture**: for spots in indoor and greenhouse areas, a rise of 10 percentage points (configurable) within 6 hours logs *watered*. Outdoor spots are left out because rain does the same.

A spot already logged as watered since the run or rise began is skipped. So pressing **Log watered** and then seeing the moisture rise logs the watering once.

```yaml
alias: Tell me which plants need water
triggers:
  - trigger: state
    entity_id:
      - binary_sensor.living_room_windowsill_needs_watering
      - binary_sensor.living_room_shelf_needs_watering
    to: "on"
    for: "00:30:00"
actions:
  - action: notify.notify
    data:
      message: "{{ state_attr(trigger.entity_id, 'friendly_name') }}"
```

## Actions

### `plantasaurus.log_event`

Records a care or observation event in Plantasaurus for every plant in the targeted spots. Target spot devices, any of their entities, or whole areas.

| Field | |
| --- | --- |
| `event_type` | `watered`, `fed`, `pruned`, `pest_disease`, `treated`, `flowered`, `fruited`, `harvested` or `note`. |
| `notes` | Optional text. |
| `occurred_at` | Optional. Defaults to now. |
| `data` | Optional extra details, e.g. `{"feed": "tomato"}`. |
| `instance_ids` | Optional. Only these plants (the `instance_id`s from a spot's `occupants`). |

It returns the events it created, so you can use `response_variable` in a script.

```yaml
action: plantasaurus.log_event
target:
  area_id: back_garden
data:
  event_type: fed
  notes: Tomato feed
```

### Log watering when a zone finishes

The **Log watering when an irrigation zone finishes a run** option does this for you. If you'd rather control it yourself, for example to add conditions, use an automation. Plantasaurus knows which irrigation zone waters each spot. That's the `irrigation_zone_device_id` attribute on each spot's Plants sensor. So one automation can cover every zone:

```yaml
alias: Log watering when an irrigation zone finishes
triggers:
  - trigger: state
    entity_id:
      - valve.front_lawn_zone
      - valve.veg_bed_zone
    from: open
    to: closed
variables:
  spots: >
    {{ states.sensor
       | selectattr('attributes.irrigation_zone_device_id', 'defined')
       | selectattr('attributes.irrigation_zone_device_id', 'eq',
                    device_id(trigger.entity_id))
       | map(attribute='entity_id') | list }}
conditions:
  - condition: template
    value_template: "{{ spots | count > 0 }}"
actions:
  - action: plantasaurus.log_event
    target:
      entity_id: "{{ spots }}"
    data:
      event_type: watered
      notes: "Irrigation: {{ state_attr(trigger.entity_id, 'friendly_name') }}"
```

## Dashboard

With the default options, spot devices sit in their areas. So Home Assistant's built-in **Areas** dashboard already groups them. For one card listing every area, its spots and what grows in each, use a Markdown card:

```yaml
type: markdown
title: Plants by spot
content: >
  {%- set spots = states.sensor
       | selectattr('attributes.occupants', 'defined')
       | sort(attribute='attributes.sort_order')
       | list %}
  {%- for area, items in spots | groupby('attributes.area') %}
  ## {{ area }}
  {%- for spot in items %}
  {%- set problem = device_entities(device_id(spot.entity_id))
       | select('search', '_problem$') | first %}
  **{{ spot.attributes.spot }}**{{ ' ⚠️' if is_state(problem, 'on') }}
  {%- for plant in spot.attributes.occupants %}
  - {{ plant.name }}{{ ' ×' ~ plant.quantity if plant.quantity > 1 }}
  {%- else %}
  - *empty*
  {%- endfor %}
  {% endfor %}
  {%- endfor %}
```

With two areas it renders like this (⚠️ marks a spot whose Problem sensor is on):

```text
Back Garden
  Flowerbed
  - Boston fern
Living Room
  Windowsill ⚠️
  - Boston fern ×3
  - Monty
  Shelf
  - empty
```

The status sensors work well as badges or tile cards, one section per spot. For a picture, use a **Picture entity** card with a spot's or plant's Photo entity.

## Options

**Settings → Devices & services → Plantasaurus → Configure**

| Option | Default | |
| --- | --- | --- |
| Refresh interval | 5 min | How often to fetch plants, spots and ranges. Sensor readings update straight away regardless. |
| Include archived spots | Off | Show archived spots as devices too. |
| Put new spot devices in the matching area | On | Places each new spot device in the Home Assistant area named like its Plantasaurus area. When it's off, devices go in no area and their names include the area (*Living Room Windowsill*), because spot names repeat across areas. Only affects devices created after the change. |
| Allow high soil moisture after watering for | 24 h | Soil moisture above the range this soon after watering is `settling`, not a problem. 0 turns this off. |
| Log watering when an irrigation zone finishes a run | Off | See [Watering and feeding](#watering-and-feeding). |
| Log watering when indoor soil moisture jumps | Off | See [Watering and feeding](#watering-and-feeding). |
| Soil moisture jump that counts as watering | 10 % | In percentage points, within 6 hours. |
| Area label prefix for technical names | `Area` | Areas labelled with this prefix (e.g. *Area GF-02*) give new spot entities technical IDs, such as `sensor.gf_02_windowsill_plants`. See [Technical area names](#technical-area-names). Leave it empty to turn this off. |

### Technical area names

If you give your Home Assistant areas a label holding a short technical name, spot entities use that name in their IDs. For example, if the area *Living Room* has the label **Area GF-02**, its spots' entities become:

```text
sensor.gf_02_windowsill_plants
sensor.gf_02_windowsill_soil_moisture_status
binary_sensor.gf_02_windowsill_problem
button.gf_02_windowsill_log_watered
```

- The label must start with the prefix (`Area` by default, change it in the options). After the prefix comes a space or colon, then the name: `Area GF-02` and `Area: GF-02` both work. Matching ignores upper and lower case.
- The device keeps its normal name (*Windowsill*) and still shows in the *Living Room* area. Only entity IDs change.
- Entities in areas without such a label keep the area name.
- This applies only when an entity is first created. Existing entity IDs never change, including any you renamed yourself. Label an area **before** adding the integration, or before adding spots to it, if you want its entities named this way. HA's *Recreate entity IDs* keeps technical names already given.
- If you move a spot's device to another area, entities created after the move use the new area's name.

## Troubleshooting

- **"The API token was refused"**: the token was revoked, or its user was disabled. Home Assistant asks for a new one. Create it under **Settings → API tokens** in Plantasaurus.
- **"…has a different server id…"**: a different Plantasaurus server now answers at the configured address. Or the server's data folder was reset, which gives it a new id. If you moved the server on purpose, set `PLANTASAURUS_SERVER_ID` on the server to the old id. You can find it in this integration's diagnostics. Otherwise remove and re-add the integration.
- **A status says `no_sensor`**: check that the spot (or, for air humidity, its area) is linked to a device in Plantasaurus. Then check that the device has a sensor with the right device class.
- **Download diagnostics** from the integration's menu to see exactly what the server sent. The API token is removed.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: open the dev container, then run `scripts/develop` to start Home Assistant with the integration, `python3 -m pytest` for the tests, and `scripts/lint` before committing.
