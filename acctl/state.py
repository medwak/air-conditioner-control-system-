"""Data types shared between drivers and the controller."""
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, List


class Fault(str, Enum):
    NONE = "none"
    SENSOR = "sensor_fault"
    FREEZE = "coil_freeze"
    OVERTEMP = "coil_overtemp"


@dataclass
class Reading:
    """One snapshot of sensor values. None means the sensor failed."""
    room_temp: Optional[float]
    coil_temp: Optional[float] = None      # evaporator / coil temperature
    humidity: Optional[float] = None       # % RH
    timestamp: float = 0.0


@dataclass
class Output:
    """Desired actuator state."""
    compressor: bool = False
    reversing_valve: bool = False          # True = heat pump heating
    fan_speed: int = 0                     # 0 = off, 1..N
    louver_swing: bool = False


@dataclass
class Status:
    power: bool
    mode: str
    setpoint: float
    room_temp: Optional[float]
    humidity: Optional[float]
    output: Output
    fault: Fault
    faults_active: List[str] = field(default_factory=list)
    compressor_lockout_s: float = 0.0
