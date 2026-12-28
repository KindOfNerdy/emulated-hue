# Changelog

## 0.5.5-dev.1

- Test: aiorun 2025.1.1 → 2026.12.1 (Dependabot #35).
- Segment strips: hue turns along the colour wheel (`fade_ms`, as in 0.5.4).

## 0.5.1-dev.1

- Segment strips: colours change at once on a scene cut; only the brightness fades out.

## 0.5.0-dev.3

- Segment strips: `dark_threshold` defaults to 30 %, dark zones switch off earlier.

## 0.5.0-dev.2

- Segment strips: each segment shows its hue at full strength, much darker segments are switched off (`dark_threshold`, default 15 %). The strip only has one brightness; dim colours turned whitish and flickered before.

## 0.5.0-dev.1

- New option `segment_strips`: export an LED strip with addressable segments (Zigbee2MQTT `segment_colors`, e.g. Aqara T1) as several zone lights; the zones are blended into a gradient, highlights fade out slowly.

## 0.4.2-dev.1

- Fix: the light `config` in the Hue API is no longer nested twice (`config.config`), it matches a real bridge now.
- Fix: links in Home Assistant notifications (pairing, cleanup) include the HTTP port if it is not 80.

## 0.4.0-dev.7

- Fix: colour temperature works with current Home Assistant again. It only reports and accepts kelvin now; the add-on converts to and from the mireds of the Hue API (state, range and commands). Before, clients always saw 153 and setting a colour temperature failed.
- Dependabot: zeroconf, uvloop and getmac are no longer held back; patch and minor updates are merged automatically once the start test passed.

## 0.4.0-dev.6

- Updated: python-slugify 7.0.0 → 9.2.0, hass-client 0.1.5 → 0.1.6 (no more hanging when Home Assistant cannot be reached).
- Fix: brightness reported to Hue clients is capped at 254 (Home Assistant goes up to 255).
- Fix: the saved light state is used again at startup until Home Assistant reports the current one; an invalid saved state is ignored with a warning.

## 0.4.0-dev.5

- Updated: uvloop 0.17.0 → 0.23.0, getmac 0.8.3 → 0.9.6, tzlocal 4.2 → 5.4.5, aiorun 2022.11.1 → 2025.1.1, netaddr 0.8.0 → 1.3.0.

## 0.4.0-dev.4

- zeroconf 0.47.4 → 0.154.0 (fixes the open security advisories); mDNS registration unchanged.
- Start test: checks that the bridge answers mDNS (`_hue._tcp.local.`) and SSDP with its bridge id.

## 0.4.0-dev.3

- With verbose logging, every exported light is logged at startup as the Hue API serves it (type and state), so an install can be checked without pairing.
- Start test: switches two lights through the Hue API and checks the Home Assistant service calls (turn_on with brightness and hs colour, turn_off).

## 0.4.0-dev.2

- pydantic 1.10 → 2.14: `EntityState` uses the pydantic 2 API; `hue_saturation` is stored as floats, as Home Assistant reports it (pydantic 2 no longer truncates fractional values to int).
- Start test: the fake Home Assistant now also serves an `hs` colour light with fractional `hs_color`.

## 0.4.0-dev.1

- First development build: same code as release 0.3.13, packaged with own host ports (8080/8443), own data directory and without host networking.
