import asyncio
import json
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

router = APIRouter()
_subscribers: set[asyncio.Queue] = set()
_main_loop: asyncio.AbstractEventLoop | None = None

KEEPALIVE_SEC = 10
MAX_QUEUE = 100

# Headers that stop reverse proxies (Cloudflare, Nginx) from buffering or
# compressing the stream. Without them Cloudflare can hold the response and
# eventually fail it with a 520.
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}


def set_event_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _main_loop
    _main_loop = loop


def _enqueue(queue: asyncio.Queue, item: tuple[str, dict]) -> None:
    try:
        queue.put_nowait(item)
    except asyncio.QueueFull:
        pass  # slow/stalled client; drop rather than grow unbounded


def broadcast_event(payload: dict, event: str = "metric_update") -> None:
    if not _main_loop:
        return
    for queue in list(_subscribers):
        _main_loop.call_soon_threadsafe(_enqueue, queue, (event, payload))


async def _stream(request: Request) -> AsyncGenerator[str, None]:
    queue: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUE)
    _subscribers.add(queue)
    try:
        # Flush bytes immediately so proxies see a live stream, and tell the
        # browser how long to wait before reconnecting.
        yield "retry: 5000\n: connected\n\n"
        while True:
            if await request.is_disconnected():
                break
            try:
                event, payload = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_SEC)
                yield f"event: {event}\ndata: {json.dumps(payload)}\n\n"
            except TimeoutError:
                yield ": keepalive\n\n"
    finally:
        _subscribers.discard(queue)


@router.get("/events")
async def events(request: Request):
    return StreamingResponse(_stream(request), media_type="text/event-stream", headers=SSE_HEADERS)
