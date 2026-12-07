"""Controllers for emulated_hue."""

import asyncio
import logging

from emulated_hue.utils import load_json

from . import scheduler
from .config import Config
from .homeassistant import HomeAssistantController, parse_include_labels
from .models import Controller
from .scheduler import add_scheduler, remove_scheduler  # noqa
from .segment_strip import SegmentStrip, parse_segment_strips

LOGGER = logging.getLogger(__name__)

# written by the Supervisor with the add-on options
SUPERVISOR_OPTIONS_FILE = "/data/options.json"


async def async_start(
    url, token, data_path, http_port, https_port, use_default_ports
) -> Controller:
    """Initialize all controllers."""
    ctl = Controller()
    ctl.loop = asyncio.get_event_loop()
    # the HA client is initialized in the async_start because it needs a running loop
    ctl.controller_hass = HomeAssistantController(url=url, token=token)
    ctl.config_instance = Config(ctl, data_path, http_port, https_port, use_default_ports)
    await ctl.controller_hass.connect()
    # optional filter: only export lights carrying one of these HA label_ids.
    # The add-on option (comma separated) takes precedence over the key in
    # emulated_hue.json.
    option_labels = parse_include_labels(load_json(SUPERVISOR_OPTIONS_FILE).get("include_labels"))
    json_labels = parse_include_labels(ctl.config_instance.get_storage_value("include_labels"))
    if json_labels and not option_labels:
        LOGGER.info(
            "emulated_hue.json contains include_labels %s (still used). To manage it "
            "in the add-on configuration, enter this in the option include_labels: %s",
            sorted(json_labels),
            ",".join(sorted(json_labels)),
        )
    elif json_labels and json_labels != option_labels:
        LOGGER.warning(
            "include_labels in emulated_hue.json %s is ignored, the add-on option %s "
            "takes precedence.",
            sorted(json_labels),
            sorted(option_labels),
        )
    include_labels = option_labels or json_labels
    if include_labels:
        ctl.controller_hass.include_labels = include_labels
        LOGGER.info(
            "include_labels %s (from %s): exporting %s of %s lights",
            sorted(include_labels),
            "add-on option" if option_labels else "emulated_hue.json",
            len(ctl.controller_hass.get_entities()),
            len(ctl.controller_hass.items_by_domain("light")),
        )
    # LED strips exported as zone lights: add-on option, else key in emulated_hue.json
    strip_option = load_json(SUPERVISOR_OPTIONS_FILE).get("segment_strips")
    strip_source = "add-on option"
    if not strip_option:
        strip_option = ctl.config_instance.get_storage_value("segment_strips")
        strip_source = "emulated_hue.json"
    strips: dict[str, SegmentStrip] = {}
    for conf in parse_segment_strips(strip_option):
        if conf.entity_id in strips:
            LOGGER.warning("segment_strips lists %s twice, using the last entry", conf.entity_id)
        strips[conf.entity_id] = SegmentStrip(ctl.controller_hass, conf)
    ctl.controller_hass.segment_strips = strips
    for strip in strips.values():

        async def strip_changed(event: str, event_details, strip=strip) -> None:
            state = ctl.controller_hass.get_state(strip.config.entity_id, attribute=None)
            strip.strip_state_changed((state or {}).get("state"))

        ctl.controller_hass.register_state_changed_callback(strip_changed, strip.config.entity_id)
        LOGGER.info(
            "Segment strip %s (from %s): %s zones (%s) over %s segments via %s",
            strip.config.entity_id,
            strip_source,
            strip.config.zones,
            ", ".join(strip.config.zone_names),
            strip.config.segments,
            strip.config.mqtt_topic,
        )
    # after a cleanup restart: give freed lights an id and notify in Home Assistant
    await ctl.config_instance.async_report_cleanup()
    return ctl


async def async_stop(ctl: Controller) -> None:
    """Shutdown all controllers."""
    await scheduler.async_stop()
    if ctl.controller_hass:
        for strip in (ctl.controller_hass.segment_strips or {}).values():
            strip.stop()
    try:
        await ctl.controller_hass.disconnect()
    except AttributeError:
        # controller_hass is not initialized if home assistant isn't connected
        pass
