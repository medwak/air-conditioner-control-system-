"""Simple thermal simulator of a room + split air conditioner."""
import random
from typing import Callable, Optional

from ..state import Output, Reading
from .base import Driver


class SimDriver(Driver):
    """First-order room model.

    dT/dt = (T_out - T)/tau  +  heat_load  -  cooling_power(compressor, fan, valve)
    Time advances only when `advance(dt)` is called, so it works with a fake
    clock in tests and with a real loop in the CLI.
    """

    def __init__(self, room_temp: float = 31.0, outdoor_temp: float = 33.0,
                 humidity: float = 70.0, tau_s: float = 3600.0,
                 cool_rate_c_per_s: float = 0.012, internal_load_c_per_s: float = 0.0004,
                 noise: float = 0.0, seed: Optional[int] = 1):
        self.room = room_temp
        self.outdoor = outdoor_temp
        self.humidity = humidity
        self.tau = tau_s
        self.cool_rate = cool_rate_c_per_s
        self.load = internal_load_c_per_s
        self.noise = noise
        self.coil = room_temp - 2.0
        self.out = Output()
        self.fail_room_sensor = False
        self.stuck_coil: Optional[float] = None     # force a coil temperature
        self.time = 0.0
        self._rng = random.Random(seed)

    def advance(self, dt: float) -> None:
        o = self.out
        d = (self.outdoor - self.room) / self.tau + self.load
        fan_factor = {0: 0.0, 1: 0.6, 2: 0.8, 3: 1.0}.get(o.fan_speed, 1.0)
        if o.compressor and o.fan_speed > 0:
            power = self.cool_rate * fan_factor
            d += power if o.reversing_valve else -power
            target_coil = (self.room + 25.0) if o.reversing_valve else (self.room - 14.0)
            self.humidity = max(20.0, self.humidity - 0.004 * dt * fan_factor)
        else:
            target_coil = self.room
            self.humidity = min(90.0, self.humidity + 0.0005 * dt)
        self.room += d * dt
        self.coil += (target_coil - self.coil) * min(1.0, dt / 60.0)
        self.time += dt

    def read(self) -> Reading:
        room = None if self.fail_room_sensor else \
            self.room + self._rng.gauss(0, self.noise) if self.noise else self.room
        coil = self.stuck_coil if self.stuck_coil is not None else self.coil
        return Reading(room_temp=room, coil_temp=coil, humidity=self.humidity,
                       timestamp=self.time)

    def write(self, out: Output) -> None:
        self.out = out

    def close(self) -> None:
        self.out = Output()
