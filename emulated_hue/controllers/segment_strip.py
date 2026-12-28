"""
Segment strips: one addressable LED strip exported as several zone lights.

A Hue client (e.g. a Philips TV with Ambilight+Hue) sees one virtual light per
zone. The zone colors are blended into a gradient over all segments of the
strip and sent as a single Zigbee2MQTT `segment_colors` command via the
Home Assistant `mqtt.publish` service, at most every `interval_ms`.

Brightness rises at once and decays slowly (`decay_ms`), so short highlights
stay visible although the strip is only updated a few times per second. The
strip itself switches colors hard, so the hue turns over a few updates along
the color wheel (`fade_ms`). The strip has a single brightness: segments show their hue at full strength, much
darker ones are switched off (`dark_threshold`).
"""

from __future__ import annotations

import asyncio
import colorsys
import json
import logging
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from emulated_hue import const

if TYPE_CHECKING:
    from .homeassistant import HomeAssistantController

LOGGER = logging.getLogger(__name__)

ZONE_SEPARATOR = "__zone_"
DEFAULT_ZONE_NAMES = {2: ["bottom", "top"], 3: ["bottom", "middle", "top"]}

BRIGHTNESS_STEP = 8
COLOR_STEP = 8
HUE_TOLERANCE = 32  # max channel change (0-255) that is not sent on its own
# a segment keeps its color slot unless another one is closer by this much (RGB distance)
SEGMENT_STICKINESS = 32
RETRY_SECONDS = 5

RGB = tuple[float, float, float]
BLACK: RGB = (0.0, 0.0, 0.0)


def zone_entity_id(strip_entity_id: str, index: int) -> str:
    """Return the virtual entity_id of a zone (index starts at 0)."""
    return f"{strip_entity_id}{ZONE_SEPARATOR}{index + 1}"


def split_zone_entity_id(entity_id: str) -> tuple[str, int] | None:
    """Return (strip entity_id, zone index) for a virtual zone entity_id."""
    base, sep, number = entity_id.rpartition(ZONE_SEPARATOR)
    if not sep or not number.isdigit():
        return None
    return base, int(number) - 1


def xy_to_rgb(x: float, y: float, brightness: int = 255) -> RGB:
    """Convert CIE xy + brightness (0-255) to RGB 0-255 (wide gamut, gamma corrected)."""
    if y <= 0:
        return BLACK
    z = 1.0 - x - y
    big_y = brightness / 255
    big_x = big_y / y * x
    big_z = big_y / y * z
    r = big_x * 1.656492 - big_y * 0.354851 - big_z * 0.255038
    g = -big_x * 0.707196 + big_y * 1.655397 + big_z * 0.036152
    b = big_x * 0.051713 - big_y * 0.121364 + big_z * 1.011530
    rgb = [max(c, 0.0) for c in (r, g, b)]
    # scale into range before gamma so the hue is kept
    top = max(rgb)
    if top > 1:
        rgb = [c / top for c in rgb]
    rgb = [12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in rgb]
    # keep the requested brightness as the value of the strongest channel
    top = max(rgb)
    if top <= 0:
        return BLACK
    scale = brightness / 255 / top
    return tuple(min(c * scale, 1.0) * 255 for c in rgb)  # type: ignore[return-value]


def rgb_to_xy(color: RGB) -> tuple[float, float]:
    """Convert RGB 0-255 to CIE xy (wide gamut, inverse of xy_to_rgb)."""
    lin = [c / 255 for c in color]
    lin = [((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in lin]
    r, g, b = lin
    big_x = r * 0.664511 + g * 0.154324 + b * 0.162028
    big_y = r * 0.283881 + g * 0.668433 + b * 0.047685
    big_z = r * 0.000088 + g * 0.072310 + b * 0.986039
    total = big_x + big_y + big_z
    if total <= 0:
        return (0.3127, 0.329)  # D65 white
    return (round(big_x / total, 4), round(big_y / total, 4))


def kelvin_to_rgb(kelvin: float) -> RGB:
    """Approximate a white of the given color temperature (Tanner Helland)."""
    temp = max(1000.0, min(kelvin, 40000.0)) / 100
    if temp <= 66:
        r = 255.0
        g = 99.4708025861 * math.log(temp) - 161.1195681661
        b = 0.0 if temp <= 19 else 138.5177312231 * math.log(temp - 10) - 305.0447927307
    else:
        r = 329.698727446 * (temp - 60) ** -0.1332047592
        g = 288.1221695283 * (temp - 60) ** -0.0755148492
        b = 255.0
    return tuple(max(0.0, min(c, 255.0)) for c in (r, g, b))  # type: ignore[return-value]


def hass_data_to_rgb(data: dict, previous: RGB) -> RGB:
    """
    Turn light.turn_on service data into an RGB color (0-255) incl. brightness.

    Without a brightness in the data the zone keeps its current brightness.
    """
    brightness = data.get(const.HASS_ATTR_BRIGHTNESS)
    if brightness is None:
        brightness = max(previous) if max(previous) > 0 else 255
    if const.HASS_ATTR_XY_COLOR in data:
        x, y = data[const.HASS_ATTR_XY_COLOR]
        return xy_to_rgb(x, y, brightness)
    if const.HASS_ATTR_RGB_COLOR in data:
        color: RGB = tuple(float(c) for c in data[const.HASS_ATTR_RGB_COLOR])  # type: ignore[assignment]
    elif const.HASS_ATTR_HS_COLOR in data:
        hue, sat = data[const.HASS_ATTR_HS_COLOR]
        color = tuple(c * 255 for c in colorsys.hsv_to_rgb(hue / 360, sat / 100, 1.0))  # type: ignore[assignment]
    elif const.HASS_ATTR_COLOR_TEMP_KELVIN in data:
        color = kelvin_to_rgb(data[const.HASS_ATTR_COLOR_TEMP_KELVIN])
    else:
        color = previous if max(previous) > 0 else (255.0, 255.0, 255.0)
    return scale_to_brightness(color, brightness)


def scale_to_brightness(color: RGB, brightness: float) -> RGB:
    """Scale a color so its strongest channel equals brightness (0-255)."""
    top = max(color)
    if top <= 0:
        return BLACK
    return tuple(c * brightness / top for c in color)  # type: ignore[return-value]


def gradient(zone_colors: list[RGB], segments: int) -> list[RGB]:
    """Interpolate zone colors (bottom first) linearly over all segments."""
    zones = len(zone_colors)
    if zones == 1:
        return [zone_colors[0]] * segments
    result = []
    for seg in range(segments):
        # segment center and zone centers on the same 0..1 axis
        pos = (seg + 0.5) / segments * zones - 0.5
        low = max(0, min(int(math.floor(pos)), zones - 2))
        frac = max(0.0, min(pos - low, 1.0))
        a, b = zone_colors[low], zone_colors[low + 1]
        result.append(tuple(a[k] + (b[k] - a[k]) * frac for k in range(3)))  # type: ignore[misc]
    return result


def reduce_colors(
    colors: list[tuple[int, int, int]],
    max_colors: int,
    previous: list[tuple[int, int, int]] | None = None,
) -> list[tuple[int, int, int]]:
    """
    Merge the most similar colors until at most max_colors distinct ones remain.

    Zigbee2MQTT sends one Zigbee command per distinct color, so fewer colors
    mean a faster update of the strip.
    """
    black = (0, 0, 0)
    palette: dict[tuple[int, int, int], int] = {}
    for color in colors:
        if color != black:
            palette[color] = palette.get(color, 0) + 1
    # black (zone off) is never merged with a lit color, it keeps its own slot
    limit = max(1, max_colors - (1 if black in colors else 0))
    clusters = [(list(color), count) for color, count in palette.items()]
    while len(clusters) > limit:
        best = None
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                dist = sum((clusters[i][0][k] - clusters[j][0][k]) ** 2 for k in range(3))
                if best is None or dist < best[0]:
                    best = (dist, i, j)
        _, i, j = best  # type: ignore[misc]
        (ci, ni), (cj, nj) = clusters[i], clusters[j]
        merged = [(ci[k] * ni + cj[k] * nj) / (ni + nj) for k in range(3)]
        clusters[i] = (merged, ni + nj)
        del clusters[j]
    centers = [tuple(round(c) for c in center) for center, _ in clusters]

    def distance(a, b) -> float:
        return math.dist(a, b)

    def nearest(index, color):
        if color == black:
            return black
        best = min(centers, key=lambda c: distance(c, color))
        before = previous[index] if previous else black
        if before == black:
            return best
        # keep the slot of the last update unless another color fits clearly better,
        # so segments at a boundary do not flip between neighbouring colors
        kept = min(centers, key=lambda c: distance(c, before))
        if distance(kept, color) <= distance(best, color) + SEGMENT_STICKINESS:
            return kept
        return best

    return [nearest(i, color) for i, color in enumerate(colors)]  # type: ignore[misc]


def full_hue(color: RGB | tuple[int, int, int]) -> tuple[int, int, int]:
    """Scale a color to full strength, rounded to COLOR_STEP (only the hue is kept)."""
    top = max(color)
    if top <= 0:
        return (0, 0, 0)
    return tuple(  # type: ignore[return-value]
        min(255, round(c * 255 / top / COLOR_STEP) * COLOR_STEP) for c in color
    )


def segment_hues(
    colors: list[RGB],
    brightness: float,
    dark_threshold: int,
    max_colors: int,
    previous: list[tuple[int, int, int]] | None = None,
) -> list[tuple[int, int, int]]:
    """
    Turn gradient colors into what the strip can show.

    Zigbee2MQTT converts each segment color to xy, so the strength of a color is
    lost and the strip has one brightness for all segments. Every segment gets
    its hue at full strength; segments darker than dark_threshold percent of the
    brightest one are switched off (black). previous (the colors of the last
    update) keeps segments in their color slot, see reduce_colors.
    """
    limit = brightness * dark_threshold / 100
    hues = [full_hue(c) if max(c) >= max(limit, 1) else (0, 0, 0) for c in colors]
    # merged colors are averages: bring them back to full strength
    return [full_hue(c) for c in reduce_colors(hues, max_colors, previous)]


GREY_SATURATION = 0.05  # below this a color has no usable hue (white, grey)


def fade_hue(shown: RGB, target: RGB, step: float) -> RGB:
    """
    Turn the hue of shown towards target along the color wheel.

    One call turns the hue by at most `step` of a half turn and changes the
    saturation by at most `step`, so complementary colors take 1 / step calls
    and pass through the colors in between instead of grey or white. Only the
    hue matters: the result may have any strength. A black start or step >= 1
    returns the target at once.
    """
    if step >= 1 or max(shown) <= 0 or max(target) <= 0:
        return target
    h_s, s_s, _ = colorsys.rgb_to_hsv(*(c / max(shown) for c in shown))
    h_t, s_t, _ = colorsys.rgb_to_hsv(*(c / max(target) for c in target))
    turn = (h_t - h_s + 0.5) % 1.0 - 0.5  # shortest way round, -0.5..0.5
    if abs(turn) <= step / 2 and abs(s_t - s_s) <= step:
        return target
    if s_s < GREY_SATURATION:
        hue = h_t  # from white: no hue to turn from, only the saturation fades
    elif s_t < GREY_SATURATION:
        hue = h_s  # to white: keep the hue while the saturation fades
    else:
        hue = (h_s + max(-step / 2, min(turn, step / 2))) % 1.0
    sat = s_s + max(-step, min(s_t - s_s, step))
    return tuple(c * 255 for c in colorsys.hsv_to_rgb(hue, sat, 1.0))  # type: ignore[return-value]


def peak_hold(shown: RGB, target: RGB, alpha: float, hue_step: float = 1.0) -> RGB:
    """
    Hold the brightness of a zone and turn its hue smoothly.

    The hue turns towards the target by hue_step (see fade_hue), so a scene cut
    is spread over a few updates instead of one hard switch.
    Rising brightness follows at once, falling brightness decays by alpha. A zone
    that goes black keeps its last hue while it fades out.
    """
    level_shown, level_target = max(shown), max(target)
    if level_target >= level_shown:
        level = level_target
    else:
        level = level_shown + (level_target - level_shown) * alpha
    hue = fade_hue(shown, target, hue_step) if level_target > 0 else shown
    top = max(hue)
    if top <= 0:
        return BLACK
    return tuple(c * level / top for c in hue)  # type: ignore[return-value]


@dataclass
class SegmentStripConfig:
    """Settings of one strip (add-on option `segment_strips`)."""

    entity_id: str
    mqtt_topic: str
    segments: int = 10
    zones: int = 3
    zone_names: list[str] = field(default_factory=list)
    interval_ms: int = 350
    decay_ms: int = 1000
    fade_ms: int = 700
    max_colors: int = 5
    dark_threshold: int = 30

    @classmethod
    def from_dict(cls, data: dict) -> SegmentStripConfig:
        """Validate one entry of the option list."""
        entity_id = str(data.get("entity_id", "")).strip()
        topic = str(data.get("mqtt_topic", "")).strip().rstrip("/")
        if not entity_id.startswith("light.") or not topic:
            raise ValueError("entity_id (light.*) and mqtt_topic are required")
        if not topic.endswith("/set"):
            topic += "/set"
        zones = int(data.get("zones") or 3)
        segments = int(data.get("segments") or 10)
        if not 1 <= zones <= segments:
            raise ValueError(f"zones must be between 1 and segments ({segments})")
        names = data.get("zone_names") or []
        if isinstance(names, str):
            names = names.split(",")
        names = [str(name).strip() for name in names if str(name).strip()]
        if not names:
            names = DEFAULT_ZONE_NAMES.get(zones, [f"zone {i + 1}" for i in range(zones)])
        if len(names) != zones:
            raise ValueError(f"zone_names needs {zones} names, got {len(names)}")
        return cls(
            entity_id=entity_id,
            mqtt_topic=topic,
            segments=segments,
            zones=zones,
            zone_names=names,
            interval_ms=int(data.get("interval_ms") or 350),
            decay_ms=int(data.get("decay_ms") if data.get("decay_ms") is not None else 1000),
            fade_ms=int(data.get("fade_ms") if data.get("fade_ms") is not None else 700),
            max_colors=int(data.get("max_colors") or 5),
            dark_threshold=int(
                data.get("dark_threshold") if data.get("dark_threshold") is not None else 30
            ),
        )


def parse_segment_strips(value: Any) -> list[SegmentStripConfig]:
    """Parse the option list, skipping (and logging) invalid entries."""
    result = []
    for entry in value or []:
        try:
            result.append(SegmentStripConfig.from_dict(entry))
        except (TypeError, ValueError, AttributeError) as err:
            LOGGER.error("Ignoring invalid segment_strips entry %s: %s", entry, err)
    return result


class SegmentStrip:
    """Runtime state of one strip: zone targets, shown colors and the update loop."""

    def __init__(self, hass: HomeAssistantController, config: SegmentStripConfig) -> None:
        """Initialize the strip."""
        self.hass = hass
        self.config = config
        self.zone_power = [False] * config.zones
        self.zone_color: list[RGB] = [(255.0, 255.0, 255.0)] * config.zones
        self._shown: list[RGB] = [BLACK] * config.zones
        self._last_sent: tuple | None = None
        self._was_busy = False
        self._strip_on: bool | None = None
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()

    @property
    def zone_entity_ids(self) -> list[str]:
        """Return the virtual entity_ids of all zones (bottom first)."""
        return [zone_entity_id(self.config.entity_id, i) for i in range(self.config.zones)]

    def zone_state(self, index: int, strip_state: dict | None) -> dict:
        """Return a Home Assistant like state dict for a zone."""
        strip_state = strip_state or {}
        attrs = strip_state.get(const.HASS_ATTR, {})
        name = attrs.get("friendly_name") or self.config.entity_id
        if strip_state.get("state") in (const.HASS_STATE_UNAVAILABLE, None):
            state = const.HASS_STATE_UNAVAILABLE
        else:
            state = const.HASS_STATE_ON if self.zone_power[index] else const.HASS_STATE_OFF
        color = self.zone_color[index]
        zone_attrs = {
            "friendly_name": f"{name} {self.config.zone_names[index]}",
            const.HASS_ATTR_SUPPORTED_COLOR_MODES: [const.HASS_COLOR_MODE_XY],
            "color_mode": const.HASS_COLOR_MODE_XY,
            const.HASS_ATTR_BRIGHTNESS: round(max(color)) if self.zone_power[index] else None,
            const.HASS_ATTR_XY_COLOR: rgb_to_xy(color),
        }
        return {
            "entity_id": zone_entity_id(self.config.entity_id, index),
            "state": state,
            const.HASS_ATTR: zone_attrs,
        }

    def set_zone(self, index: int, power: bool, data: dict | None = None) -> None:
        """Store a new target for a zone; the update loop sends it."""
        self.zone_power[index] = power
        if power and data:
            self.zone_color[index] = hass_data_to_rgb(data, self.zone_color[index])
        self._ensure_task()
        self._wake.set()

    def strip_state_changed(self, state: str | None) -> None:
        """Forget what was sent when the real strip was switched outside the add-on."""
        expected = const.HASS_STATE_ON if self._strip_on else const.HASS_STATE_OFF
        if self._strip_on is None or state == expected:
            return
        self._strip_on = None
        self._last_sent = None
        if any(self.zone_power):
            # zones are on: bring the strip back to their colors
            self._ensure_task()
            self._wake.set()

    def _ensure_task(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._async_loop())

    def stop(self) -> None:
        """Stop the update loop."""
        if self._task:
            self._task.cancel()

    async def _async_loop(self) -> None:
        interval = self.config.interval_ms / 1000
        while True:
            await self._wake.wait()
            self._wake.clear()
            try:
                busy = await self._async_render()
            except Exception:  # keep the loop alive and retry the same state
                LOGGER.exception("Updating segment strip %s failed", self.config.entity_id)
                await asyncio.sleep(RETRY_SECONDS)
                busy = True
            await asyncio.sleep(interval)
            if busy:
                # colors are still decaying: render again without a new command
                self._wake.set()

    def _decay_alpha(self) -> float:
        if self.config.decay_ms <= 0:
            return 1.0
        return 1 - math.exp(-self.config.interval_ms / self.config.decay_ms)

    def _hue_step(self) -> float:
        """Part of a half turn of the color wheel per update (1 = at once)."""
        if self.config.fade_ms <= 0:
            return 1.0
        return self.config.interval_ms / self.config.fade_ms

    async def _async_render(self) -> bool:
        """Send the current gradient if it changed; return True while still decaying."""
        if not any(self.zone_power):
            self._shown = [BLACK] * self.config.zones
            if self._strip_on is not False:
                await self._async_publish({"state": "OFF"})
                self._strip_on = False
                self._last_sent = None
            return False

        targets = [
            self.zone_color[i] if self.zone_power[i] else BLACK for i in range(self.config.zones)
        ]
        alpha, hue_step = self._decay_alpha(), self._hue_step()
        self._shown = [
            peak_hold(s, t, alpha, hue_step) for s, t in zip(self._shown, targets, strict=True)
        ]
        busy = any(
            abs(s[k] - t[k]) > 2
            for s, t in zip(self._shown, targets, strict=True)
            for k in range(3)
        )
        if not busy:
            self._shown = targets
        # the last step of a fade or decay is sent even if small, so the strip ends on the target
        settled = self._was_busy and not busy
        self._was_busy = busy

        brightness = max(max(c) for c in self._shown)
        if brightness < 1:
            colors = [(0, 0, 0)] * self.config.segments
            strip_brightness = 1
        else:
            colors = segment_hues(
                gradient(self._shown, self.config.segments),
                brightness,
                self.config.dark_threshold,
                self.config.max_colors,
                list(self._last_sent[1]) if self._last_sent else None,
            )
            # coarse steps: every brightness change is one more Zigbee command
            strip_brightness = max(
                1, min(254, round(brightness / BRIGHTNESS_STEP) * BRIGHTNESS_STEP)
            )
            # one step up or down is noise, not worth a command (the level pumps)
            if (
                self._last_sent is not None
                and self._last_sent[0] > 1
                and abs(strip_brightness - self._last_sent[0]) <= BRIGHTNESS_STEP
            ):
                strip_brightness = self._last_sent[0]

        key = (strip_brightness, tuple(colors))
        if not settled and self._last_sent is not None and self._last_sent[0] == strip_brightness:
            # small hue shifts (rounding, merging) are not worth a command: they flicker
            change = max(
                abs(a[k] - b[k])
                for a, b in zip(self._last_sent[1], colors, strict=True)
                for k in range(3)
            )
            if change <= HUE_TOLERANCE:
                return busy
        payload: dict[str, Any] = {
            "segment_colors": [
                {"segment": i + 1, "color": {"r": c[0], "g": c[1], "b": c[2]}}
                for i, c in enumerate(colors)
            ]
        }
        if self._last_sent is None or self._last_sent[0] != strip_brightness:
            payload["brightness"] = strip_brightness
        if self._strip_on is not True:
            payload["state"] = "ON"
            payload["brightness"] = strip_brightness
        await self._async_publish(payload)
        self._strip_on = True
        self._last_sent = key
        return busy

    async def _async_publish(self, payload: dict) -> None:
        await self.hass.call_service(
            "mqtt",
            "publish",
            {"topic": self.config.mqtt_topic, "payload": json.dumps(payload)},
        )
