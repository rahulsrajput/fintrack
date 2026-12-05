"""Backend-neutral state boundary. Future adapters implement this contract."""
from abc import ABC, abstractmethod


class BaseStorage(ABC):
    @abstractmethod
    def read(self) -> dict:
        """Return a validated application state."""

    @abstractmethod
    def write(self, values: dict) -> None:
        """Commit a validated application state, or raise without losing data."""
