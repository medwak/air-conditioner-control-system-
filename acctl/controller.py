"""Core control logic: modes, hysteresis, compressor protection and safety.

The controller is pure logic: feed it a Reading with step(), get back the
Output the actuators should take. Time comes from an injectable clock so the
logic is fully testable without sleeping.
"""
import math
import time
from enum import Enum
from typing import Callable, List, Optional, Union

from .config import Config
from .state import Fault, Output, Reading, Status


class Mode(str, Enum):
    COOL = "cool"
    HEAT = "heat"
    FAN = "fan"
    DRY = "dry"
    AUTO = "auto"


class Command:
    """Names of commands accepted by Controller.apply() (used by CLI/API)."""
    POWER = "power"
    MODE = "mode"
    SETPOINT = "setpoint"
    FAN = "fan"
    SWING = "swing"
    TIMER = "timer"


FanSetting = Union[str, int]  # "auto" or 1..N


class Controller:
    def __init__(self, config: Optional[Config] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.cfg = config or Config()
        self.cfg.validate()
        self.clock = clock

        # user settings
        self.power = False
        self.mode = Mode.COOL
        self.setpoint = self.cfg.setpoint_default
        self.fan_setting: FanSetting = "auto"
        self.swing = False
        self._off_timer_at: Optional[float] = None

        # internal state
        now = self.clock()
        self._demand = False            # hysteresis state (wants compressor)
        self._comp_on = False
        self._comp_changed = now        # boot counts as "just stopped"
        self._valve_heat = False
        self._auto_heat = False
        self._fault_freeze = False
        self._fault_over = False
        self._last_good_sensor = now
        self._sensor_fault = False
        self._fan_off_at: Optional[float] = None
        self._last_output = Output()
        self._last_reading: Optional[Reading] = None

    # ------------------------------------------------------------------ commands
    def set_power(self, on: bool) -> None:
        self.power = bool(on)
        if not self.power:
            self._off_timer_at = None
            self._demand = False

    def set_mode(self, mode: Union[Mode, str]) -> None:
        mode = Mode(mode)
        if mode is Mode.HEAT and not self.cfg.heat_pump:
            raise ValueError("this unit has no heating (heat_pump=False)")
        if mode != self.mode:
            self._demand = False
        self.mode = mode

    def set_setpoint(self, temp: float) -> float:
        if not math.isfinite(temp):
            raise ValueError("setpoint must be a finite number")
        self.setpoint = min(self.cfg.setpoint_max, max(self.cfg.setpoint_min, float(temp)))
        return self.setpoint

    def set_fan(self, setting: FanSetting) -> None:
        if setting == "auto":
            self.fan_setting = "auto"
            return
        n = int(setting)
        if not 1 <= n <= self.cfg.fan_speeds:
            raise ValueError(f"fan speed must be 1..{self.cfg.fan_speeds} or 'auto'")
        self.fan_setting = n

    def set_swing(self, on: bool) -> None:
        self.swing = bool(on)

    def set_off_timer(self, seconds: Optional[float]) -> None:
        """Power off after `seconds`; None cancels."""
        if seconds is None:
            self._off_timer_at = None
        elif seconds <= 0:
            raise ValueError("timer must be > 0 seconds")
        else:
            self._off_timer_at = self.clock() + seconds

    def apply(self, command: str, value=None) -> None:
        """Generic command entry point."""
        handlers = {
            Command.POWER: self.set_power,
            Command.MODE: self.set_mode,
            Command.SETPOINT: self.set_setpoint,
            Command.FAN: self.set_fan,
            Command.SWING: self.set_swing,
            Command.TIMER: self.set_off_timer,
        }
        if command not in handlers:
            raise ValueError(f"unknown command: {command}")
        handlers[command](value)

    # -------------------------------------------------------------------- safety
    def _sensor_ok(self, r: Reading, now: float) -> bool:
        lo, hi = self.cfg.room_temp_valid
        valid = (r.room_temp is not None and math.isfinite(r.room_temp)
                 and lo <= r.room_temp <= hi)
        if valid:
            self._last_good_sensor = now
            self._sensor_fault = False
        elif now - self._last_good_sensor >= self.cfg.sensor_timeout_s:
            self._sensor_fault = True
        return not self._sensor_fault

    def _update_coil_faults(self, r: Reading) -> None:
        c = r.coil_temp
        if c is None or not math.isfinite(c):
            return  # coil sensor optional; latch state unchanged
        cfg = self.cfg
        # freeze only matters while cooling/drying; latch with hysteresis
        if c <= cfg.freeze_trip_c:
            self._fault_freeze = True
        elif c >= cfg.freeze_clear_c:
            self._fault_freeze = False
        if c >= cfg.coil_overtemp_c:
            self._fault_over = True
        elif c <= cfg.coil_overtemp_clear_c:
            self._fault_over = False

    def _current_fault(self) -> Fault:
        if self._sensor_fault:
            return Fault.SENSOR
        if self._fault_over:
            return Fault.OVERTEMP
        if self._fault_freeze:
            return Fault.FREEZE
        return Fault.NONE

    # ------------------------------------------------------------------- helpers
    def _effective_mode(self, t: float) -> Mode:
        if self.mode is not Mode.AUTO:
            return self.mode
        if not self.cfg.heat_pump:
            return Mode.COOL
        db = self.cfg.auto_deadband
        if t > self.setpoint + db:
            self._auto_heat = False
        elif t < self.setpoint - db:
            self._auto_heat = True
        return Mode.HEAT if self._auto_heat else Mode.COOL

    def _hysteresis(self, value: float, target: float, band: float, cooling: bool) -> bool:
        """Update and return the demand latch. cooling=True: demand when value high."""
        if cooling:
            if value >= target + band:
                self._demand = True
            elif value <= target - band:
                self._demand = False
        else:
            if value <= target - band:
                self._demand = True
            elif value >= target + band:
                self._demand = False
        return self._demand

    def _auto_fan(self, error: float) -> int:
        n = self.cfg.fan_speeds
        e = abs(error)
        if e >= self.cfg.fan_high_error:
            return n
        if e >= self.cfg.fan_med_error:
            return max(1, min(n, 2))
        return 1

    def _set_compressor(self, on: bool, now: float) -> None:
        if on != self._comp_on:
            self._comp_on = on
            self._comp_changed = now
            if not on:
                self._fan_off_at = now

    def lockout_remaining(self) -> float:
        now = self.clock()
        if self._comp_on:
            return max(0.0, self.cfg.min_on_s - (now - self._comp_changed))
        return max(0.0, self.cfg.min_off_s - (now - self._comp_changed))

    # ---------------------------------------------------------------------- step
    def step(self, reading: Reading) -> Output:
        now = self.clock()
        cfg = self.cfg
        self._last_reading = reading

        if self._off_timer_at is not None and now >= self._off_timer_at:
            self.set_power(False)

        sensor_ok = self._sensor_ok(reading, now)
        self._update_coil_faults(reading)
        fault = self._current_fault()

        # ---- hard stops: safety overrides every timing rule
        if fault is Fault.SENSOR:
            self._set_compressor(False, now)
            self._demand = False
            out = Output(False, self._valve_heat, 0, False)
            self._last_output = out
            return out

        protective = fault in (Fault.FREEZE, Fault.OVERTEMP)
        if protective:
            self._set_compressor(False, now)
            self._demand = False
            # run fan at max to thaw / cool the coil (only if unit is powered)
            fan = cfg.fan_speeds if self.power else 0
            out = Output(False, self._valve_heat, fan, self.swing and self.power)
            self._last_output = out
            return out

        if not self.power:
            self._set_compressor(False, now)
            out = Output(False, self._valve_heat, self._overrun_fan(now), False)
            self._last_output = out
            return out

        t = reading.room_temp
        mode = self._effective_mode(t)
        want_heat = mode is Mode.HEAT
        compressor_wanted = False
        fan = 0

        if mode is Mode.FAN:
            fan = self.fan_setting if self.fan_setting != "auto" else 1
        elif mode is Mode.DRY:
            h = reading.humidity
            if h is not None and math.isfinite(h):
                compressor_wanted = self._hysteresis(
                    h, cfg.humidity_target, cfg.humidity_band / 2, cooling=True)
            else:
                self._demand = False
            fan = 1
            want_heat = False
        else:
            compressor_wanted = self._hysteresis(
                t, self.setpoint, cfg.hysteresis, cooling=not want_heat)
            error = t - self.setpoint
            fan = self.fan_setting if self.fan_setting != "auto" else self._auto_fan(error)

        # ---- reversing valve: only change with compressor stopped long enough
        if mode in (Mode.COOL, Mode.HEAT, Mode.AUTO, Mode.DRY, Mode.FAN):
            if want_heat != self._valve_heat and mode not in (Mode.FAN,):
                if self._comp_on:
                    compressor_wanted = False          # stop first
                elif now - self._comp_changed >= cfg.mode_change_off_s:
                    self._valve_heat = want_heat       # safe to switch
                else:
                    compressor_wanted = False          # wait out the delay
                if self._valve_heat != want_heat:
                    compressor_wanted = False

        # ---- compressor timing protection
        if compressor_wanted and not self._comp_on:
            if now - self._comp_changed >= cfg.min_off_s:
                self._set_compressor(True, now)
        elif not compressor_wanted and self._comp_on:
            valve_forcing_stop = want_heat != self._valve_heat
            if now - self._comp_changed >= cfg.min_on_s or valve_forcing_stop \
                    or mode is Mode.FAN:
                self._set_compressor(False, now)

        if not self._comp_on and mode in (Mode.COOL, Mode.HEAT, Mode.AUTO):
            # in a thermostat mode with the compressor idle: keep only the
            # overrun period, then let the fan rest
            fan = self._overrun_fan(now) or (fan if self.fan_setting != "auto" else 0)

        out = Output(self._comp_on, self._valve_heat, int(fan), self.swing and fan > 0)
        self._last_output = out
        return out

    def _overrun_fan(self, now: float) -> int:
        if self._fan_off_at is None:
            return 0
        if now - self._fan_off_at < self.cfg.fan_overrun_s:
            return 1
        self._fan_off_at = None
        return 0

    # -------------------------------------------------------------------- status
    def status(self) -> Status:
        r = self._last_reading
        faults: List[str] = []
        if self._sensor_fault:
            faults.append(Fault.SENSOR.value)
        if self._fault_over:
            faults.append(Fault.OVERTEMP.value)
        if self._fault_freeze:
            faults.append(Fault.FREEZE.value)
        return Status(
            power=self.power,
            mode=self.mode.value,
            setpoint=self.setpoint,
            room_temp=r.room_temp if r else None,
            humidity=r.humidity if r else None,
            output=self._last_output,
            fault=self._current_fault(),
            faults_active=faults,
            compressor_lockout_s=round(self.lockout_remaining(), 1),
        )
