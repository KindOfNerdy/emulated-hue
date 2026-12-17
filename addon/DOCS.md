# Emulated HUE (Fork)

Options: `http_port`, `https_port`, `use_default_ports_for_discovery`, `verbose`
(as in the official add-on), `include_labels` and `segment_strips` (see below).

## Lowest free light ID

A new light gets the lowest unused ID instead of `max + 1`. Existing entries
and IDs are not changed.

## Notification for IDs above 63

If a new light gets an ID above 63, the log shows a warning and Home Assistant
shows a notification (some clients, e.g. a Philips TV, only list IDs up to 63).
The notification has a **Clean up now** link. It makes a backup
(`emulated_hue.json.cleanup-<time>`), removes light entries that are not
exported (missing in Home Assistant or filtered by `include_labels`), gives the
light a free ID and restarts the add-on. A second notification confirms it.
Lights used in groups or scenes keep their ID. The link works once.

## Label filter (`include_labels`)

Only export lights that carry one of these Home Assistant labels. Set the
add-on option `include_labels` (comma separated, e.g. `ambilight`), or add a
top-level key to `emulated_hue.json`:

```json
"include_labels": ["ambilight"]
```

- The add-on option wins if both are set. Empty and no key means all lights are exported (as before).
- Use the label ID (e.g. `ambilight`), not the display name.
- Only labels set on the light entity itself count, not labels of its device or area.
- Filtered-out lights keep their entries and IDs in the JSON.
- The labels are read when the add-on starts. Restart the add-on after
  changing labels in Home Assistant or this option.
- The log shows `include_labels [...]: exporting N of M lights` at startup.
- Room groups built from Home Assistant areas ignore the filter.

## LED strips as zone lights (`segment_strips`)

Some LED strips can color each segment separately, e.g. the Aqara LED Strip T1
in Zigbee2MQTT (`segment_colors`). Home Assistant only sees one light for it.
With this option the add-on exports the strip as several zone lights instead,
e.g. bottom, middle and top. A Hue client like a Philips TV with Ambilight+Hue
colors each zone; the add-on blends the zones into a gradient over all segments.

```yaml
segment_strips:
  - entity_id: light.led_strip
    mqtt_topic: zigbee2mqtt/LED Strip
    segments: 10
    zones: 3
    zone_names: bottom,middle,top
```

- `entity_id`: the strip's light entity in Home Assistant. It is replaced by the
  zone lights (also when `include_labels` is set).
- `mqtt_topic`: the Zigbee2MQTT topic of the strip (`/set` is added). The
  MQTT integration must be set up in Home Assistant; the add-on sends one
  `mqtt.publish` per update.
- `segments`: number of segments. Aqara T1: 5 per metre (2 m = 10). Segment 1 is
  the first zone (bottom).
- `zones`: number of zone lights (default 3).
- `zone_names`: comma separated, one per zone. The light name is
  `<strip name> <zone name>`. Default: `bottom,middle,top` for 3 zones,
  otherwise `zone 1`, `zone 2`, …
- `interval_ms`: minimum time between two updates (default 350). Each distinct
  color is one Zigbee command, so very short intervals can lose updates.
- `decay_ms`: how long the brightness takes to fade after a bright scene
  (default 1000, 0 = off). Rising brightness is shown at once, so short
  highlights stay visible.
- `fade_ms`: how long a change to the opposite colour takes (default 700,
  0 = at once). The strip switches colours hard, so the add-on turns the hue
  along the colour wheel over a few updates; smaller changes are faster.
- `max_colors`: the gradient is reduced to this many colors (default 5).
- `dark_threshold`: segments darker than this percentage of the brightest zone
  are switched off (default 30). Zigbee2MQTT sends only the hue of each segment
  and one brightness for the whole strip, so a segment cannot be dimmed on its
  own; the strip brightness follows the brightest zone.

After adding a strip, restart the add-on and search for new lights in the
client. Remove the old single strip light there. On a Philips TV, place the
zone lights on top of each other (e.g. left bottom, left, left top).

## Updates

The add-on uses a prebuilt image per version. It is rebuilt every Monday when the
base image changes or Debian security updates are available, and after Dependabot
updates; each rebuild gets a new patch version and a GitHub release, so Home
Assistant offers it as an update.
