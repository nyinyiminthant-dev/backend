import logging
from http import HTTPStatus
from json import JSONDecodeError
from typing import Any

import httpx
from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger(__name__)

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_CODES = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    56: "light freezing drizzle",
    57: "dense freezing drizzle",
    61: "light rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "light snow",
    73: "moderate snow",
    75: "heavy snow",
    77: "snow grains",
    80: "light rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "light snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with light hail",
    99: "thunderstorm with heavy hail",
}


class _GeocodingLocation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    latitude: float
    longitude: float
    country: str | None = None


class _GeocodingResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    results: list[_GeocodingLocation] = Field(default_factory=list)


class _CurrentWeather(BaseModel):
    model_config = ConfigDict(extra="ignore")

    time: str
    temperature_2m: float
    apparent_temperature: float | None = None
    relative_humidity_2m: int | None = None
    weather_code: int
    wind_speed_10m: float | None = None


class _DailyWeather(BaseModel):
    model_config = ConfigDict(extra="ignore")

    time: list[str]
    weather_code: list[int]
    temperature_2m_max: list[float]
    temperature_2m_min: list[float]
    precipitation_probability_max: list[int | None] | None = None


class _ForecastResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    timezone: str
    current: _CurrentWeather
    daily: _DailyWeather


class WeatherService:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client

    async def get_today(self, location: str) -> dict[str, Any]:
        normalized_location = location.strip()
        if not normalized_location:
            raise HTTPException(
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
                detail="Provide a city or location for the weather forecast.",
            )

        if self._client is not None:
            return await self._fetch_today(self._client, normalized_location)

        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0)) as client:
            return await self._fetch_today(client, normalized_location)

    async def _fetch_today(
        self, client: httpx.AsyncClient, location: str
    ) -> dict[str, Any]:
        try:
            geocoding_response = await client.get(
                GEOCODING_URL,
                params={
                    "name": location,
                    "count": 1,
                    "language": "en",
                    "format": "json",
                },
            )
            geocoding_response.raise_for_status()
            geocoding = _GeocodingResponse.model_validate(
                geocoding_response.json()
            )
            if not geocoding.results:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Could not find that location. Try a nearby city name.",
                )

            match = geocoding.results[0]
            forecast_response = await client.get(
                FORECAST_URL,
                params={
                    "latitude": match.latitude,
                    "longitude": match.longitude,
                    "current": (
                        "temperature_2m,apparent_temperature,"
                        "relative_humidity_2m,weather_code,wind_speed_10m"
                    ),
                    "daily": (
                        "weather_code,temperature_2m_max,temperature_2m_min,"
                        "precipitation_probability_max"
                    ),
                    "timezone": "auto",
                    "forecast_days": 1,
                },
            )
            forecast_response.raise_for_status()
            forecast = _ForecastResponse.model_validate(forecast_response.json())
            if not (
                forecast.daily.time
                and forecast.daily.weather_code
                and forecast.daily.temperature_2m_max
                and forecast.daily.temperature_2m_min
            ):
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="The weather provider returned an incomplete forecast.",
                )

            daily = forecast.daily
            current = forecast.current
            place = f"{match.name}, {match.country}" if match.country else match.name
            precipitation_chance = (
                daily.precipitation_probability_max[0]
                if daily.precipitation_probability_max
                else None
            )
            return {
                "provider": "Open-Meteo",
                "location": place,
                "timezone": forecast.timezone,
                "current": {
                    "time": current.time,
                    "conditions": self._condition(current.weather_code),
                    "temperature_c": current.temperature_2m,
                    "feels_like_c": current.apparent_temperature,
                    "relative_humidity_percent": current.relative_humidity_2m,
                    "wind_speed_kmh": current.wind_speed_10m,
                },
                "today": {
                    "date": daily.time[0],
                    "conditions": self._condition(daily.weather_code[0]),
                    "high_c": daily.temperature_2m_max[0],
                    "low_c": daily.temperature_2m_min[0],
                    "precipitation_probability_percent": precipitation_chance,
                },
            }
        except HTTPException:
            raise
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The weather provider timed out. Please try again.",
            ) from exc
        except httpx.HTTPStatusError as exc:
            logger.warning(
                "Weather provider returned an HTTP error",
                extra={"status_code": exc.response.status_code},
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The weather provider is temporarily unavailable.",
            ) from exc
        except httpx.RequestError as exc:
            logger.warning("Could not reach weather provider", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not reach the weather provider. Please try again.",
            ) from exc
        except (JSONDecodeError, ValidationError) as exc:
            logger.warning("Weather provider returned invalid data", exc_info=exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The weather provider returned an invalid response.",
            ) from exc

    @staticmethod
    def _condition(code: int) -> str:
        return WEATHER_CODES.get(code, "unknown conditions")
