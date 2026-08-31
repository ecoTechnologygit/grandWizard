from __future__ import annotations

from typing import Callable
from uuid import uuid4

OpaqueIdGenerator = Callable[[], str]


def new_opaque_id() -> str:
    """Return a collision-resistant opaque identifier safe for object keys."""
    return str(uuid4())


def generated_id(generator: OpaqueIdGenerator | None, label: str) -> str:
    value = (generator or new_opaque_id)()
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} cannot be blank")
    return value.strip()
