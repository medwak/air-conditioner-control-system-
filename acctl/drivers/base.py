"""Driver interface: how the controller talks to hardware (real or simulated)."""
from abc import ABC, abstractmethod

from ..state import Output, Reading


class Driver(ABC):
    @abstractmethod
    def read(self) -> Reading:
        """Return the latest sensor values (None for a failed sensor)."""

    @abstractmethod
    def write(self, out: Output) -> None:
        """Drive the actuators to the requested state."""

    def close(self) -> None:
        """Release hardware. Must leave all outputs OFF."""
