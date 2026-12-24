"""Base entity for Thermacell LIV integration."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, TypeVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

if TYPE_CHECKING:
    from .coordinator import ThermacellLivCoordinator

T = TypeVar("T", bound="ThermacellLivEntity")


def _left_account(coordinator: ThermacellLivCoordinator, node_id: str | None) -> bool:
    """Whether a hub left the account, by the same list that deletes its device.

    Its entities were deleted with the device, so they must be added again if it
    returns. Until then it can still be in coordinator.data after a failed update.
    """
    account = coordinator.account_node_ids
    return bool(account) and node_id is not None and node_id not in account


def setup_dynamic_entities(
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    factory: Callable[[], list[Entity]],
) -> None:
    """Discover optional entities after each successful capability refresh."""
    coordinator: ThermacellLivCoordinator = config_entry.runtime_data["coordinator"]
    known: dict[str, str | None] = {}  # unique ID to hub, None for account-wide entities

    @callback
    def discover() -> None:
        for unique_id in [uid for uid, node_id in known.items() if _left_account(coordinator, node_id)]:
            del known[unique_id]
        entities = []
        for entity in factory():
            node_id = getattr(entity, "_node_id", None)
            if entity.unique_id and entity.unique_id not in known and not _left_account(coordinator, node_id):
                known[entity.unique_id] = node_id
                entities.append(entity)
        if entities:
            async_add_entities(entities)

    discover()
    config_entry.async_on_unload(coordinator.async_add_listener(discover))


def create_entities_for_devices(
    config_entry: ConfigEntry,
    entity_factory: Callable[[ThermacellLivCoordinator, str, str], T],
) -> list[T]:
    """Create entities for all devices in coordinator.

    This helper extracts the common pattern used across all platforms.

    Args:
        config_entry: The config entry containing runtime_data
        entity_factory: Factory function that creates entities

    Returns:
        List of created entities
    """
    coordinator: ThermacellLivCoordinator = config_entry.runtime_data["coordinator"]
    entities: list[T] = []

    for node_id, node_data in coordinator.data.items():
        for device_name in node_data.get("devices", {}):
            entities.append(entity_factory(coordinator, node_id, device_name))

    return entities


async def async_setup_platform_entities(
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    *entity_factories: Callable[[ThermacellLivCoordinator, str, str], ThermacellLivEntity],
) -> None:
    """Set up entities for a platform using factory functions.

    Args:
        config_entry: The config entry containing runtime_data
        async_add_entities: Callback to add entities
        entity_factories: One or more factory functions to create entities
    """
    coordinator: ThermacellLivCoordinator = config_entry.runtime_data["coordinator"]
    known: set[str] = set()

    @callback
    def discover() -> None:
        known.difference_update([node_id for node_id in known if _left_account(coordinator, node_id)])
        entities: list[ThermacellLivEntity] = []
        for node_id, node_data in coordinator.data.items():
            if node_id in known or _left_account(coordinator, node_id):
                continue
            for device_name in node_data.get("devices", {}):
                for factory in entity_factories:
                    entities.append(factory(coordinator, node_id, device_name))
            known.add(node_id)
        if entities:
            async_add_entities(entities, update_before_add=True)

    discover()
    config_entry.async_on_unload(coordinator.async_add_listener(discover))


class ThermacellLivEntity(CoordinatorEntity["ThermacellLivCoordinator"]):
    """Base entity for Thermacell LIV devices."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: ThermacellLivCoordinator, node_id: str, device_name: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._node_id = node_id
        self._device_name = device_name

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information."""
        node_data = self.coordinator.get_node_data(self._node_id)
        if node_data is None:
            raise HomeAssistantError(f"Node {self._node_id} not found in coordinator data")
        return DeviceInfo(
            identifiers={(DOMAIN, self._node_id)},
            name=f"Thermacell LIV {node_data.get('name', 'Hub')}",
            manufacturer="Thermacell",
            model="Thermacell LIV Hub",
            sw_version=node_data.get("fw_version", "Unknown"),
        )

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.last_update_success and self.coordinator.is_node_online(self._node_id)
