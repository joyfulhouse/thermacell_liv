"""Only rejected credentials may start reauthentication; a login outage must not.

The setup, polling and config flow tests drive the real pythermacell client against a local HTTP server,
so they cover the library's classification as well as the integration's handling.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest
from pythermacell import ThermacellClient, TransientAuthenticationError
from pythermacell.auth import AuthenticationHandler

from custom_components import thermacell_liv
from custom_components.thermacell_liv.config_flow import CannotConnect, InvalidAuth, validate_input
from custom_components.thermacell_liv.coordinator import ThermacellLivCoordinator
from homeassistant.config_entries import ConfigEntryState, current_entry
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed

CREDENTIALS = {"username": "user@example.com", "password": "synthetic"}
OUTAGES = [429, 500, 503]


@pytest.fixture
async def cloud():
    """Serve a login endpoint and a node list whose statuses the test controls."""
    state = {"login": 200, "nodes": 401, "logins": 0, "headers": {}}

    async def login(_request):
        state["logins"] += 1
        return web.json_response({}, status=state["login"], headers=state["headers"])

    async def nodes(_request):
        return web.json_response({"nodes": []}, status=state["nodes"])

    app = web.Application()
    app.router.add_post("/v1/login2", login)
    app.router.add_get("/v1/user/nodes", nodes)
    async with TestClient(TestServer(app)) as http:
        base_url = str(http.make_url("")).rstrip("/")
        handler = AuthenticationHandler(**CREDENTIALS, base_url=base_url, session=http.session)
        client = ThermacellClient(**CREDENTIALS, base_url=base_url, session=http.session, auth_handler=handler)
        yield state, client, handler


@pytest.fixture(params=["expired", "revoked"])
def session_end(request):
    """End the session by age (login before the request) or by a 401 on the request."""

    def end(handler):
        handler.access_token = "old"
        handler.user_id = "user"
        handler.last_authenticated_at = datetime.now(UTC) if request.param == "revoked" else None

    return end


@pytest.mark.parametrize("status", OUTAGES)
async def test_login_outage_during_polling_keeps_retrying(cloud, session_end, status):
    state, client, handler = cloud
    coordinator = ThermacellLivCoordinator(MagicMock(), client)
    session_end(handler)
    state["login"] = status

    with pytest.raises(UpdateFailed, match="Login temporarily unavailable"):
        await coordinator._async_update_data()

    assert state["logins"] == 1


@pytest.mark.parametrize(
    "header,delay",
    [
        ("900", 900),
        ("5", 60),  # never faster than the configured interval
        ("0", 60),
        ("999999", 3600),  # never silent for more than an hour
        (None, 60),
        ("Wed, 21 Oct 2026 07:28:00 GMT", 60),  # not parsed by the library
    ],
)
async def test_login_retry_after_sets_next_poll(cloud, session_end, header, delay):
    """Home Assistant must schedule the next poll after the time the login service asked for."""
    state, client, handler = cloud
    hass = MagicMock(is_stopping=False)
    hass.loop.time.return_value = 1000.0
    coordinator = ThermacellLivCoordinator(hass, client, scan_interval=60)
    coordinator.async_add_listener(MagicMock())
    session_end(handler)
    state["login"] = 429
    state["headers"] = {"Retry-After": header} if header is not None else {}

    await coordinator.async_refresh()

    assert state["logins"] == 1
    assert isinstance(coordinator.last_exception, UpdateFailed)
    # Home Assistant adds a random offset of less than a second.
    assert int(hass.loop.call_at.call_args.args[0] - 1000) == delay


@pytest.mark.parametrize("status", [401, 403])
async def test_refused_login_during_polling_starts_reauth(cloud, session_end, status):
    state, client, handler = cloud
    coordinator = ThermacellLivCoordinator(MagicMock(), client)
    session_end(handler)
    state["login"] = status

    with pytest.raises(ConfigEntryAuthFailed, match="Authentication failed"):
        await coordinator._async_update_data()


@pytest.mark.parametrize(
    "status,expected",
    [*((status, ConfigEntryNotReady) for status in OUTAGES), (401, ConfigEntryAuthFailed)],
)
async def test_setup_classifies_login_failure(cloud, status, expected):
    state, client, _handler = cloud
    state["login"] = status
    entry = MagicMock(data=CREDENTIALS, options={}, state=ConfigEntryState.SETUP_IN_PROGRESS)
    token = current_entry.set(entry)
    try:
        with (
            patch.object(thermacell_liv, "async_get_clientsession"),
            patch.object(thermacell_liv, "ThermacellClient", return_value=client),
            patch("custom_components.thermacell_liv.features.Store") as store,
            pytest.raises(expected),
        ):
            store.return_value.async_load = AsyncMock(return_value=None)
            await thermacell_liv.async_setup_entry(MagicMock(), entry)
    finally:
        current_entry.reset(token)
    # The library logs in on the first request, so setup must have polled.
    assert state["logins"] == 1


@pytest.mark.parametrize("status,expected", [*((status, CannotConnect) for status in OUTAGES), (401, InvalidAuth)])
async def test_config_flow_classifies_login_failure(cloud, status, expected):
    state, client, _handler = cloud
    state["login"] = status
    with (
        patch("custom_components.thermacell_liv.config_flow.async_get_clientsession"),
        patch("custom_components.thermacell_liv.config_flow.ThermacellClient", return_value=client),
        pytest.raises(expected),
    ):
        await validate_input(MagicMock(), CREDENTIALS)


async def test_polling_recovers_after_login_outage():
    """The poll after an outage succeeds without any user action."""
    client = MagicMock()
    client.get_devices = AsyncMock(side_effect=TransientAuthenticationError("HTTP 503", status=503))
    coordinator = ThermacellLivCoordinator(MagicMock(), client)
    coordinator.features = MagicMock(async_refresh=AsyncMock())
    coordinator._device_to_node_data = MagicMock(return_value={"devices": {}})
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    device = MagicMock(node_id="node", is_online=True)
    client.get_devices = AsyncMock(return_value=[device])
    assert set(await coordinator._async_update_data()) == {"node"}
