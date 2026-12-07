"""Controller for Home Assistant communication."""

import logging
from collections.abc import Awaitable, Callable

from hass_client import HomeAssistantClient
from hass_client.exceptions import NotConnected

from emulated_hue.const import (
    HASS_ATTR_ENTITY_ID,
    HASS_DOMAIN_HOMEASSISTANT,
    HASS_DOMAIN_PERSISTENT_NOTIFICATION,
    HASS_SERVICE_PERSISTENT_NOTIFICATION_CREATE,
    HASS_SERVICE_PERSISTENT_NOTIFICATION_DISMISS,
    HASS_SERVICE_TURN_OFF,
    HASS_SERVICE_TURN_ON,
)

from .segment_strip import SegmentStrip, split_zone_entity_id

LOGGER = logging.getLogger(__name__)


def parse_include_labels(value: str | list | None) -> set[str]:
    """Return label_ids from a comma separated string or a list (empty = no filter)."""
    if isinstance(value, str):
        value = value.split(",")
    return {str(label).strip() for label in value or [] if str(label).strip()}


class HomeAssistantController(HomeAssistantClient):
    """Abstraction on hass client API."""

    # label_ids from "include_labels" in emulated_hue.json (None = export all)
    include_labels: set[str] | None = None
    # strips exported as zone lights, by strip entity_id (add-on option segment_strips)
    segment_strips: dict[str, SegmentStrip] | None = None

    def _zone(self, entity_id: str) -> tuple[SegmentStrip, int] | None:
        """Return (strip, zone index) if entity_id is a virtual strip zone."""
        if not self.segment_strips or not (parts := split_zone_entity_id(entity_id)):
            return None
        strip = self.segment_strips.get(parts[0])
        if strip is None or not 0 <= parts[1] < strip.config.zones:
            return None
        return strip, parts[1]

    async def async_turn_off(self, entity_id: str) -> None:
        """
        Turn off a generic entity in Home Assistant.

            :param entity_id: The ID of the entity.
            :param data: The service data.
        """
        if zone := self._zone(entity_id):
            zone[0].set_zone(zone[1], False)
            return
        data = {HASS_ATTR_ENTITY_ID: entity_id}
        await self.call_service(HASS_DOMAIN_HOMEASSISTANT, HASS_SERVICE_TURN_OFF, data)

    async def async_turn_on(self, entity_id: str, data: dict) -> None:
        """
        Turn on a generic entity in Home Assistant.

            :param entity_id: The ID of the entity.
            :param data: The service data.
        """
        if zone := self._zone(entity_id):
            zone[0].set_zone(zone[1], True, data)
            return
        data[HASS_ATTR_ENTITY_ID] = entity_id
        await self.call_service(HASS_DOMAIN_HOMEASSISTANT, HASS_SERVICE_TURN_ON, data)

    def get_entity_state(self, entity_id: str) -> dict:
        """
        Get the state of an entity in Home Assistant.

            :param entity_id: The ID of the entity.
        """
        if zone := self._zone(entity_id):
            strip, index = zone
            return strip.zone_state(index, self.get_state(strip.config.entity_id, attribute=None))
        return self.get_state(entity_id, attribute=None)

    def get_device_attributes(self, device_id: str) -> dict:
        """Get the attributes of a device in Home Assistant."""
        return self.device_registry.get(device_id)

    def get_device_id_from_entity_id(self, entity_id: str) -> str | None:
        """Get the device ID from an entity ID."""
        return self.entity_registry.get(entity_id, {}).get("device_id")

    async def async_create_notification(
        self,
        msg: str,
        notification_id: str,
        title: str = "Emulated Hue Bridge",
    ) -> None:
        """
        Create a notification in Home Assistant.

            :param msg: The message to display in the notification.
            :param notification_id: The ID of the notification.
            :param title: The title of the notification.
        """
        await self.call_service(
            HASS_DOMAIN_PERSISTENT_NOTIFICATION,
            HASS_SERVICE_PERSISTENT_NOTIFICATION_CREATE,
            {
                "notification_id": notification_id,
                "title": title,
                "message": msg,
            },
        )

    async def async_dismiss_notification(self, notification_id: str) -> None:
        """
        Dismisses a notification in Home Assistant.

            :param notification_id: The ID of the notification.
        """
        await self.call_service(
            HASS_DOMAIN_PERSISTENT_NOTIFICATION,
            HASS_SERVICE_PERSISTENT_NOTIFICATION_DISMISS,
            {"notification_id": notification_id},
        )

    def register_state_changed_callback(
        self, callback: Callable[..., Awaitable[None]], entity_id: str
    ) -> Callable:
        """
        Register callback to notify of state change event on an entity.

            :param callback: The callback to call when the state changes.
            :param entity_id: The ID of the entity.
            :return: A callable to remove the callback.
        """
        if zone := self._zone(entity_id):
            # zones follow the availability of the real strip
            entity_id = zone[0].config.entity_id
        return self.register_event_callback(
            callback, event_filter="state_changed", entity_filter=entity_id
        )

    def get_entities(self, domain: str = "light") -> list[str]:
        """
        Get entity_ids of a domain in Home Assistant.

        If `include_labels` is set, only entities that carry at least one of these
        labels (label_ids, set on the entity itself) are returned.

            :param domain: The domain of the entities.
            :return: A list of entity IDs.
        """
        entities = [entity["entity_id"] for entity in self.items_by_domain(domain) if entity]
        zones = []
        if domain == "light" and self.segment_strips:
            # a configured strip is replaced by its zones, independent of include_labels
            zones = [
                zone_id
                for entity_id, strip in self.segment_strips.items()
                if entity_id in entities
                for zone_id in strip.zone_entity_ids
            ]
            entities = [e for e in entities if e not in self.segment_strips]
        if not self.include_labels:
            return entities + zones
        try:
            registry = self.entity_registry
        except NotConnected:
            # registry not loaded (yet): do not silently export zero lights
            LOGGER.warning(
                "include_labels is set but the entity registry is not loaded, not filtering."
            )
            return entities + zones
        filtered = [
            entity_id
            for entity_id in entities
            if self.include_labels.intersection(registry.get(entity_id, {}).get("labels") or [])
        ]
        if not filtered and entities:
            LOGGER.warning(
                "include_labels %s matches none of the %s %s entities. "
                "Use the label_id (e.g. 'ambilight'), not the display name.",
                sorted(self.include_labels),
                len(entities),
                domain,
            )
        return filtered + zones

    async def async_get_area_entities(self, domain_filter: list | None = None) -> dict[str, dict]:
        """
        Get all areas mapped to entities contained. Excludes disabled entities.

            :return: A dictionary of devices in the area. {area_id: {name: str, entities:[entity_ids]}}
        """
        domain_filter = domain_filter if domain_filter else ["light."]
        result = self.area_registry.copy()
        for area_id in result:
            area_entities = []
            for entity in self.entity_registry.values():
                if entity["disabled_by"]:
                    # do not include disabled devices
                    continue
                # only include devices that are matched by the filter
                if domain_filter and not any(
                    entity["entity_id"].startswith(domain) for domain in domain_filter
                ):
                    continue
                device = self.device_registry.get(entity["device_id"])
                # check if entity or device attached to entity is in area
                if entity["area_id"] == area_id or (device and device["area_id"] == area_id):
                    area_entities.append(entity["entity_id"])
            # a strip is represented by its zone lights
            for strip_id, strip in (self.segment_strips or {}).items():
                if strip_id in area_entities:
                    area_entities.remove(strip_id)
                    area_entities.extend(strip.zone_entity_ids)
            result[area_id]["entities"] = area_entities
        return result
