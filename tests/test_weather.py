from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agents.tools.context import ToolContext
from app.agents.tools.weather_tools import get_weather_handler
from app.services.weather import WeatherService


def _forecast_payload() -> dict[str, object]:
    return {
        "timezone": "Asia/Yangon",
        "current": {
            "time": "2026-12-10T12:00",
            "temperature_2m": 30.2,
            "apparent_temperature": 34.1,
            "relative_humidity_2m": 68,
            "weather_code": 2,
            "wind_speed_10m": 8.4,
        },
        "daily": {
            "time": ["2026-12-10"],
            "weather_code": [61],
            "temperature_2m_max": [32.0],
            "temperature_2m_min": [24.0],
            "precipitation_probability_max": [45],
        },
    }


@pytest.mark.asyncio
async def test_weather_service_returns_current_conditions_and_todays_forecast() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/search":
            assert request.url.params["name"] == "Yangon"
            assert request.url.params["count"] == "1"
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "Yangon",
                            "country": "Myanmar",
                            "latitude": 16.87,
                            "longitude": 96.2,
                        }
                    ]
                },
            )
        if request.url.path == "/v1/forecast":
            assert request.url.params["latitude"] == "16.87"
            return httpx.Response(200, json=_forecast_payload())
        raise AssertionError(f"Unexpected weather URL: {request.url.path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        weather = await WeatherService(client).get_today(" Yangon ")

    assert weather["provider"] == "Open-Meteo"
    assert weather["location"] == "Yangon, Myanmar"
    assert weather["timezone"] == "Asia/Yangon"
    assert weather["current"]["temperature_c"] == 30.2
    assert weather["today"] == {
        "date": "2026-12-10",
        "conditions": "light rain",
        "high_c": 32.0,
        "low_c": 24.0,
        "precipitation_probability_percent": 45,
    }


@pytest.mark.asyncio
async def test_weather_service_reports_unknown_location_without_forecast_call() -> None:
    requested_paths: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        return httpx.Response(200, json={"results": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(HTTPException) as exception:
            await WeatherService(client).get_today("Not a real place")

    assert exception.value.status_code == 404
    assert requested_paths == ["/v1/search"]


@pytest.mark.asyncio
async def test_weather_service_surfaces_provider_failure_as_unavailable() -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"error": "temporarily unavailable"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(HTTPException) as exception:
            await WeatherService(client).get_today("Yangon")

    assert exception.value.status_code == 503
    assert "temporarily unavailable" in exception.value.detail


@pytest.mark.asyncio
async def test_weather_service_rejects_empty_location() -> None:
    with pytest.raises(HTTPException) as exception:
        await WeatherService().get_today("  ")

    assert exception.value.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("arguments", "expected_location"),
    [({}, "Yangon"), ({"location": "Mandalay"}, "Mandalay")],
)
async def test_weather_tool_uses_default_or_explicit_location(
    monkeypatch,
    arguments: dict[str, str],
    expected_location: str,
) -> None:
    requested_locations: list[str] = []

    class _FakeWeatherService:
        async def get_today(self, location: str) -> dict[str, str]:
            requested_locations.append(location)
            return {"location": location}

    monkeypatch.setattr(
        "app.agents.tools.weather_tools.WeatherService",
        _FakeWeatherService,
    )
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        context = ToolContext(
            user_id=uuid4(),
            conversation_id=uuid4(),
            session=session,
            default_weather_location="Yangon",
            default_timezone="Asia/Yangon",
        )
        result = await get_weather_handler(context, arguments)

    assert result["location"] == expected_location
    assert requested_locations == [expected_location]
    await engine.dispose()
