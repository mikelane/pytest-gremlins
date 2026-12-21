"""Async data fetching."""

import asyncio


async def fetch_data(resource_id: str) -> dict[str, str]:
    """Return the data for one resource."""
    if not resource_id:
        raise ValueError('Invalid resource ID')
    await asyncio.sleep(0)
    return {'id': resource_id, 'data': f'payload for {resource_id}'}


async def batch_fetch(resource_ids: list[str]) -> list[dict[str, str]]:
    """Fetch several resources concurrently."""
    return list(await asyncio.gather(*(fetch_data(resource_id) for resource_id in resource_ids)))
