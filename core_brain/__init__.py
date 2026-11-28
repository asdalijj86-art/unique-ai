"""UNIQUE AI core_brain package (Master Plan 1, Phase 3, plan §8).

The UNIQUE CORE BRAIN: provider-independent model interface
(``core_brain.providers``), intent routing, planning, tool use, document
reading, image understanding, authorized code execution, and error
handling with retry + provider fallback.
"""

from core_brain.brain import BrainError, BrainResult, CoreBrain
from core_brain.images import UnsupportedCapabilityError, describe_image

__all__ = [
    "BrainError",
    "BrainResult",
    "CoreBrain",
    "UnsupportedCapabilityError",
    "describe_image",
]
