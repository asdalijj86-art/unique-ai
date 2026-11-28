"""Image understanding (Master Plan 1, Phase 3, plan §8).

Delegates to the provider's vision capability when it has one. When the
current provider has no vision (e.g. the test mock), this raises
:class:`UnsupportedCapabilityError` with a plain message — the brain
reports "unsupported by current provider" instead of pretending to see
the image.
"""

from __future__ import annotations

from core_brain.providers.base import BaseProvider, ChatMessage, ProviderError


class UnsupportedCapabilityError(Exception):
    """The current provider cannot do what was asked (e.g. no vision)."""


def describe_image(
    provider: BaseProvider,
    image_bytes: bytes,
    image_mime: str,
    prompt: str = "Describe this image in detail.",
) -> str:
    """Ask a vision-capable provider to describe an image.

    Raises :class:`UnsupportedCapabilityError` when the provider has no
    vision, :class:`ProviderError` when the provider call itself fails.
    """
    if not provider.capabilities.vision:
        raise UnsupportedCapabilityError(
            f"Image understanding is unsupported by the current provider "
            f"({provider.name!r} has no vision capability). Switch to a "
            f"vision-capable provider such as Gemini to use it."
        )
    if not image_bytes:
        raise UnsupportedCapabilityError("No image data was provided.")
    response = provider.chat(
        [ChatMessage(role="user", content=prompt, image_bytes=image_bytes, image_mime=image_mime)]
    )
    return response.text
