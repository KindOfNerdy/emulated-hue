# Emulated HUE (Fork)

Fork of [hass-emulated-hue/core](https://github.com/hass-emulated-hue/core) for
using Home Assistant lights as an Ambilight+Hue extension.

Differences to the official add-on:

- Runs on current dependencies (the upstream image crashes at startup with pydantic 2).
- Colour temperature works with current Home Assistant again (kelvin only).
- Hue and saturation keep their decimals; brightness is capped at 254.
- The saved light state is used at startup until Home Assistant reports the current one.
- New lights get the lowest free light ID instead of `max + 1`.
- Optional `include_labels` filter: only lights carrying a given Home Assistant
  label are exported.
- Optional `segment_strips`: an LED strip with addressable segments (e.g. Aqara
  T1 via Zigbee2MQTT) shows up as several zone lights and is colored as a gradient.

It ships its own image (`ghcr.io/kindofnerdy/emulated-hue`, amd64 and aarch64),
built and security-scanned from this repository. Do not run it at the same time
as the official add-on (same ports).
