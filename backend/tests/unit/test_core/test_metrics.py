"""Unit tests for the native prometheus_client metrics endpoint."""

import pytest
from httpx import AsyncClient


@pytest.mark.unit
@pytest.mark.asyncio
async def test_metrics_endpoint_returns_prometheus_format(async_client: AsyncClient):
    """GET /metrics should return 200 with Prometheus exposition text."""
    # Trigger a request so http_requests_total has at least one sample.
    await async_client.get("/")

    response = await async_client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "http_requests_total" in response.text
