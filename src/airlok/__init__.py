"""Trusted-application SDK. Optional protocol adapters are imported separately."""

from .models import Permission, Principal, SecurityError
from .policy import Policy, Rule
from .service import Airlok
from .instrumentation import caller, guard, instrument

__all__ = [
    "Airlok",
    "Permission",
    "Policy",
    "Principal",
    "Rule",
    "SecurityError",
    "guard",
    "instrument",
    "caller",
]
__version__ = "0.5.0"
