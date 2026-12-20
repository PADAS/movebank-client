"""Connection failures and the `retry_connect_failures` option.

A call that cannot open a connection is retried by default, like any other
transport error. A caller that holds a scarce resource while it calls (the
Gundi runner holds a Movebank connection slot) can turn that off, so a call
that cannot connect gives up at once. Every other failure keeps its retries.
"""
import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from movebank_client import MovebankClient
from movebank_client.errors import MBRateLimitError


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    # The retry loop pauses 10 s between tries.
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())


@pytest.fixture
def fail_fast_client(client_settings):
    return MovebankClient(**{**client_settings, "retry_connect_failures": False})


async def _list_individuals(client, side_effect):
    """Call the API once; return how many requests went out and what was raised."""
    async with respx.mock(assert_all_called=False) as api:
        route = api.get(client.direct_read_endpoint).mock(side_effect=side_effect)
        try:
            await client.get_individuals_by_study(study_id=1)
        except Exception as exc:
            return route.call_count, exc
        return route.call_count, None


@pytest.mark.asyncio
async def test_default_retries_a_connect_timeout(movebank_client):
    calls, exc = await _list_individuals(movebank_client, httpx.ConnectTimeout(""))
    assert calls == 3
    assert type(exc) is httpx.ConnectTimeout


@pytest.mark.asyncio
async def test_fail_fast_does_not_retry_a_connect_timeout(fail_fast_client):
    calls, exc = await _list_individuals(fail_fast_client, httpx.ConnectTimeout(""))
    assert calls == 1
    # The caller sees the httpx exception itself, so it can still tell a
    # transport failure from any other error.
    assert type(exc) is httpx.ConnectTimeout


@pytest.mark.asyncio
async def test_fail_fast_does_not_retry_a_connect_error(fail_fast_client):
    calls, exc = await _list_individuals(fail_fast_client, httpx.ConnectError(""))
    assert calls == 1
    assert type(exc) is httpx.ConnectError


@pytest.mark.asyncio
async def test_fail_fast_still_retries_a_read_timeout(fail_fast_client):
    calls, exc = await _list_individuals(fail_fast_client, httpx.ReadTimeout(""))
    assert calls == 3
    assert type(exc) is httpx.ReadTimeout


@pytest.mark.asyncio
async def test_fail_fast_still_retries_a_pool_timeout(fail_fast_client):
    calls, exc = await _list_individuals(fail_fast_client, httpx.PoolTimeout(""))
    assert calls == 3
    assert type(exc) is httpx.PoolTimeout


@pytest.mark.asyncio
async def test_fail_fast_still_retries_a_server_error(fail_fast_client):
    calls, exc = await _list_individuals(fail_fast_client, httpx.Response(500))
    assert calls == 3
    assert isinstance(exc, httpx.HTTPStatusError)


@pytest.mark.asyncio
async def test_fail_fast_still_follows_rate_limit_retries(fail_fast_client):
    calls, exc = await _list_individuals(
        fail_fast_client, [httpx.Response(429, headers={"Retry-After": "0"})] * 3)
    assert calls == 3
    assert isinstance(exc, MBRateLimitError)


@pytest.mark.asyncio
async def test_fail_fast_mark_does_not_carry_over_to_the_next_call(fail_fast_client):
    calls, _ = await _list_individuals(fail_fast_client, httpx.ConnectTimeout(""))
    assert calls == 1
    calls, exc = await _list_individuals(fail_fast_client, httpx.ReadTimeout(""))
    assert calls == 3
    assert type(exc) is httpx.ReadTimeout


def test_option_defaults_to_retrying(client_settings):
    assert MovebankClient(**client_settings).retry_connect_failures is True


def test_max_http_retries_reaches_the_transport(client_settings):
    client = MovebankClient(**{**client_settings, "max_http_retries": 1})
    assert client.max_retries == 1
    assert client._session._transport._pool._retries == 1
