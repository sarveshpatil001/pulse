"""Feed interface. A feed sends normalized events to the hub."""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Protocol

from ..models import Candle

FeedEvent = dict[str, Any]
# {"type": "trade", "symbol": str, "trade": Trade}
# {"type": "book", "symbol": str, "time": int, "bids": [(price, size)], "asks": [(price, size)]}

Emit = Callable[[FeedEvent], Awaitable[None]]


class Feed(Protocol):
    name: str
    symbols: list[str]

    async def history(self, symbol: str, resolution: str, limit: int) -> list[Candle]:
        ...

    async def run(self, emit: Emit) -> None:
        ...
