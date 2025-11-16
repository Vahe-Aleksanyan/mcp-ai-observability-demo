"""Global state management for incidents and subscribers."""
import asyncio
from typing import Dict, Set, Optional

from models import IncidentStats


# Global in-memory state
_incidents: Dict[str, IncidentStats] = {}
_state_lock: Optional[asyncio.Lock] = None

# Subscribers for /incidents/live
_live_subscribers: Set[asyncio.Queue] = set()
_live_lock: Optional[asyncio.Lock] = None
_sse_task: Optional[asyncio.Task] = None


def get_state_lock() -> asyncio.Lock:
    """Lazy initialization of state lock."""
    global _state_lock
    if _state_lock is None:
        _state_lock = asyncio.Lock()
    return _state_lock


def get_live_lock() -> asyncio.Lock:
    """Lazy initialization of live subscribers lock."""
    global _live_lock
    if _live_lock is None:
        _live_lock = asyncio.Lock()
    return _live_lock


def get_incidents() -> Dict[str, IncidentStats]:
    """Get the incidents dictionary."""
    return _incidents


def get_live_subscribers() -> Set[asyncio.Queue]:
    """Get the live subscribers set."""
    return _live_subscribers


def get_sse_task() -> Optional[asyncio.Task]:
    """Get the SSE task."""
    return _sse_task


def set_sse_task(task: asyncio.Task) -> None:
    """Set the SSE task."""
    global _sse_task
    _sse_task = task

