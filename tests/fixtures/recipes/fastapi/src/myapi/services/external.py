"""Calls to an external weather API."""

from typing import Any

import httpx

WEATHER_URL = 'https://weather.example.com/v1/current'


async def fetch_weather(city: str, api_key: str) -> dict[str, Any]:
    """Return the current weather for ``city``."""
    async with httpx.AsyncClient() as client:
        response = await client.get(WEATHER_URL, params={'city': city, 'key': api_key})
        response.raise_for_status()
        return response.json()
