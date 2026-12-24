"""A hub that leaves the account and returns must get its entities back (#48)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pythermacell import ThermacellClient, TransientAuthenticationError

from custom_components.thermacell_liv.coordinator import ThermacellLivCoordinator
from custom_components.thermacell_liv.entity import async_setup_platform_entities, setup_dynamic_entities

BOTH = (200, {"nodes": ["a", "b"]})
ONLY_A = (200, {"nodes": ["a"]})
EMPTY = (200, {"nodes": []})
GROUP = SimpleNamespace(unique_id="group")  # like the group switches, not tied to a hub


@pytest.fixture(params=["platform", "dynamic"])
async def hubs(request):
    """Poll a real client and coordinator; return the entities each poll adds."""
    client = ThermacellClient("user", "synthetic", auth_handler=MagicMock(), session=MagicMock())
    client._devices.update({node: MagicMock(node_id=node, is_online=True) for node in ("a", "b")})
    coordinator = ThermacellLivCoordinator(MagicMock(is_stopping=False), client)
    coordinator.hass.loop.time.return_value = 0.0
    coordinator.features = MagicMock(async_refresh=AsyncMock())
    coordinator._device_to_node_data = MagicMock(return_value={"devices": {"Hub": {}}})
    entry = MagicMock(runtime_data={"coordinator": coordinator})
    add = MagicMock()

    async def poll(nodes, state_error=None):
        add.reset_mock()
        with (
            patch.object(client.api, "request", AsyncMock(return_value=nodes)),
            patch.object(client, "_fetch_device_state", AsyncMock(return_value=None, side_effect=state_error)),
        ):
            await coordinator.async_refresh()
        return [entity.unique_id for call in add.call_args_list for entity in call.args[0]]

    def entity(_coordinator, node_id, _name):
        return SimpleNamespace(unique_id=node_id, _node_id=node_id)

    await poll(BOTH)
    if request.param == "platform":
        await async_setup_platform_entities(entry, add, entity)
    else:
        setup_dynamic_entities(entry, add, lambda: [GROUP, *(entity(None, node, None) for node in coordinator.data)])
    assert {e.unique_id for call in add.call_args_list for e in call.args[0]} - {"group"} == {"a", "b"}
    return poll


async def test_returning_hub_gets_entities_once(hubs):
    assert await hubs(BOTH) == []
    assert await hubs(ONLY_A) == []
    assert await hubs(BOTH) == ["b"]
    assert await hubs(BOTH) == []


async def test_hub_that_left_is_not_recreated_from_old_data(hubs):
    """After a failed update, coordinator.data still contains the hub that left."""
    assert await hubs(ONLY_A, TransientAuthenticationError("HTTP 503")) == []
    assert await hubs(ONLY_A) == []
    assert await hubs(BOTH) == ["b"]


async def test_empty_account_list_does_not_duplicate_entities(hubs):
    """An empty list deletes no device, so the existing entities stay and must not be added again."""
    assert await hubs(EMPTY) == []
    assert await hubs(BOTH) == []
