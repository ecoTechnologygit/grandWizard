from __future__ import annotations

from enum import Enum
from typing import Any, Mapping

from .domain import _Identifier
from .settings import RuntimeSettings



def to_primitive(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, _Identifier):
        return value.value
    if isinstance(value, RuntimeSettings):
        return value.safe_config_payload()
    if hasattr(value, "__dataclass_fields__"):
        return {field: to_primitive(getattr(value, field)) for field in value.__dataclass_fields__}
    if isinstance(value, Mapping):
        return {to_primitive(key): to_primitive(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [to_primitive(item) for item in value]
    if isinstance(value, list):
        return [to_primitive(item) for item in value]
    return value
