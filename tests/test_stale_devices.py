"""Only the account's hub list may show that a hub was removed (#44)."""

import contextlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pythermacell import ThermacellClient

from custom_components import thermacell_liv
from custom_components.thermacell_liv.const import DOMAIN
from custom_components.thermacell_liv.coordinator import ThermacellLivCoordinator
from homeassistant.helpers.update_coordinator import UpdateFailed


@pytest.fixture
def account():
    """Real client and coordinator: hub "a" is readable, hub "b" never is."""
    client = ThermacellClient("user", "synthetic", auth_handler=MagicMock(), session=MagicMock())
    client._devices["a"] = MagicMock(node_id="a", is_online=True)
    coordinator = ThermacellLivCoordinator(MagicMock(), client)
    coordinator.features = MagicMock(async_refresh=AsyncMock())
    coordinator._device_to_node_data = MagicMock(return_value={"devices": {}})
    registered = {node: MagicMock(id=f"id-{node}", identifiers={(DOMAIN, node)}) for node in ("a", "b")}
    entry = MagicMock(runtime_data={"coordinator": coordinator})

    async def poll(response):
        """Poll once with this account list response and return the removed device IDs."""
        with (
            patch.object(client.api, "request", AsyncMock(side_effect=[response])),
            patch.object(client, "_fetch_device_state", AsyncMock(return_value=None)),
            patch.object(thermacell_liv.dr, "async_get") as registry,
            patch.object(thermacell_liv.dr, "async_entries_for_config_entry", return_value=registered.values()),
        ):
            with contextlib.suppress(UpdateFailed):
                coordinator.data = await coordinator._async_update_data()
            thermacell_liv._async_cleanup_stale_devices(MagicMock(), entry)
            return [call.args[0] for call in registry.return_value.async_remove_device.call_args_list]

    return coordinator, poll


async def test_unreadable_hub_in_account_is_kept(account):
    coordinator, poll = account
    for _ in range(2):
        assert await poll((200, {"nodes": ["a", "b"]})) == []
        assert set(coordinator.data) == {"a"}


async def test_hub_removed_from_account_is_removed(account):
    _, poll = account
    assert await poll((200, {"nodes": ["a", "b"]})) == []
    assert await poll((200, {"nodes": ["a"]})) == ["id-b"]


@pytest.mark.parametrize("response", [ConnectionError("offline"), (503, None), (200, None), (200, {"nodes": []})])
async def test_no_hub_is_removed_without_an_account_list(account, response):
    _, poll = account
    assert await poll(response) == []
    assert await poll((200, {"nodes": ["a", "b"]})) == []
    assert await poll(response) == []
