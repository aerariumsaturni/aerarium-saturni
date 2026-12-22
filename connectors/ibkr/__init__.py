# Connettore Interactive Brokers via Flex Web Service v3.
# Interfaccia comune: fetch() -> XML grezzo, normalize(xml) -> righe schema comune.
from .normalize import normalize, NormalizedData
from .fetch import fetch, FlexError, FlexNonTransientError, FlexTransientError

__all__ = [
    "fetch",
    "normalize",
    "NormalizedData",
    "FlexError",
    "FlexNonTransientError",
    "FlexTransientError",
]
