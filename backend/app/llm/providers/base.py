"""Shared interface and safe provider error type."""

from typing import Protocol


class LLMProvider(Protocol):
    async def generate(self, prompt: str) -> str:
        """Return raw model output for application-level validation."""


class ProviderError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason
