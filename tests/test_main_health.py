import asyncio

import pytest
from fastapi import HTTPException

from app.main import app


def _health_endpoint():
    if app is None:
        pytest.skip("FastAPI is not installed")
    return next(route.endpoint for route in app.routes if getattr(route, "path", None) == "/health")


def test_health_reports_missing_trader_task_as_unavailable():
    async def scenario():
        app.state.trader_task = None
        with pytest.raises(HTTPException) as error:
            await _health_endpoint()()
        assert error.value.status_code == 503

    asyncio.run(scenario())


def test_health_reports_running_trader_task():
    async def scenario():
        task = asyncio.get_running_loop().create_future()
        app.state.trader_task = task
        try:
            assert await _health_endpoint()() == {
                "status": "ok", "service": "quantnifty", "trader_task": "running"
            }
        finally:
            task.cancel()
            app.state.trader_task = None

    asyncio.run(scenario())


def test_health_reports_failed_trader_task_as_unavailable():
    async def scenario():
        task = asyncio.get_running_loop().create_future()
        task.set_exception(RuntimeError("simulated trader failure"))
        app.state.trader_task = task
        with pytest.raises(HTTPException) as error:
            await _health_endpoint()()
        assert error.value.status_code == 503
        assert "RuntimeError" in error.value.detail
        app.state.trader_task = None

    asyncio.run(scenario())


def test_health_reports_cancelled_trader_task_as_unavailable():
    async def scenario():
        task = asyncio.get_running_loop().create_future()
        task.cancel()
        app.state.trader_task = task
        with pytest.raises(HTTPException) as error:
            await _health_endpoint()()
        assert error.value.status_code == 503
        assert "cancelled" in error.value.detail
        app.state.trader_task = None

    asyncio.run(scenario())
