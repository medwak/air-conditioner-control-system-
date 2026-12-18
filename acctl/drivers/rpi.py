"""Raspberry Pi hardware driver.

Wiring (BCM numbering, edit PINS to suit your board):
  * Compressor contactor : relay on GPIO 17  (use a proper contactor/SSR rated
                           for the compressor - NEVER drive mains loads from a
                           GPIO pin directly)
  * Reversing valve      : relay on GPIO 27
  * Fan speed 1/2/3      : relays on GPIO 22 / 23 / 24 (one active at a time)
  * Louver swing motor   : relay on GPIO 25
  * Room sensor          : DS18B20 on 1-Wire (GPIO 4) - /sys/bus/w1/devices
  * Coil sensor          : second DS18B20 on the same 1-Wire bus
  * Humidity             : optional DHT22 on GPIO 5 (adafruit-circuitpython-dht)

Relay boards are often active-LOW; set ACTIVE_LOW accordingly.
Hardware libraries are imported lazily so the rest of the package runs on any
machine (use the simulator there).
"""
import glob
import os
import time
from typing import Dict, Optional

from ..state import Output, Reading
from .base import Driver

PINS: Dict[str, int] = {
    "compressor": 17, "valve": 27, "fan1": 22, "fan2": 23, "fan3": 24, "swing": 25,
}
ACTIVE_LOW = True
DHT_PIN = 5


def _read_ds18b20(device_id: str) -> Optional[float]:
    path = f"/sys/bus/w1/devices/{device_id}/w1_slave"
    try:
        with open(path) as f:
            lines = f.read().strip().splitlines()
        if len(lines) < 2 or not lines[0].endswith("YES"):
            return None
        raw = lines[1].split("t=")[-1]
        c = int(raw) / 1000.0
        return None if c in (85.0, -127.0) else c   # power-on / error values
    except (OSError, ValueError):
        return None


class RPiDriver(Driver):
    def __init__(self, room_sensor_id: Optional[str] = None,
                 coil_sensor_id: Optional[str] = None, use_dht: bool = False):
        import RPi.GPIO as GPIO  # type: ignore  (only on a Pi)
        self.GPIO = GPIO
        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        for pin in PINS.values():
            GPIO.setup(pin, GPIO.OUT, initial=self._level(False))
        ids = sorted(os.path.basename(p) for p in glob.glob("/sys/bus/w1/devices/28-*"))
        self.room_id = room_sensor_id or (ids[0] if ids else "")
        self.coil_id = coil_sensor_id or (ids[1] if len(ids) > 1 else "")
        self._dht = None
        if use_dht:
            import adafruit_dht, board  # type: ignore
            self._dht = adafruit_dht.DHT22(getattr(board, f"D{DHT_PIN}"))

    @staticmethod
    def _level(on: bool) -> int:
        return (0 if on else 1) if ACTIVE_LOW else (1 if on else 0)

    def read(self) -> Reading:
        room = _read_ds18b20(self.room_id) if self.room_id else None
        coil = _read_ds18b20(self.coil_id) if self.coil_id else None
        hum = None
        if self._dht is not None:
            try:
                hum = self._dht.humidity
            except RuntimeError:     # DHT sensors fail transiently; keep going
                hum = None
        return Reading(room_temp=room, coil_temp=coil, humidity=hum,
                       timestamp=time.monotonic())

    def write(self, out: Output) -> None:
        G = self.GPIO
        # fan first/last ordering is handled by the controller; here just apply
        G.output(PINS["valve"], self._level(out.reversing_valve))
        for n in (1, 2, 3):
            G.output(PINS[f"fan{n}"], self._level(out.fan_speed == n))
        G.output(PINS["swing"], self._level(out.louver_swing))
        G.output(PINS["compressor"], self._level(out.compressor))

    def close(self) -> None:
        for pin in PINS.values():
            self.GPIO.output(pin, self._level(False))
        self.GPIO.cleanup()
