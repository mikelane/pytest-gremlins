"""Batch processing."""

import asyncio


async def _process(item: int) -> int:
    await asyncio.sleep(0)
    return item * 2


async def process_items(items: list[int]) -> list[int]:
    """Process every item concurrently and return the results in input order."""
    return list(await asyncio.gather(*(_process(item) for item in items)))
