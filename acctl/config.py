"""Configuration for the air conditioner controller (all temperatures in deg C)."""
from dataclasses import dataclass, field


@dataclass
class Config:
    heat_pump: bool = True           # unit has a reversing valve (heating)

    # Setpoint limits and control band
    setpoint_min: float = 16.0
    setpoint_max: float = 30.0
    setpoint_default: float = 24.0
    hysteresis: float = 0.5          # +/- band around setpoint
    auto_deadband: float = 2.0       # AUTO mode: switch cool/heat beyond this

    # Dry mode
    humidity_target: float = 50.0    # % RH
    humidity_band: float = 5.0

    # Compressor protection (seconds)
    min_on_s: float = 60.0
    min_off_s: float = 180.0         # anti-short-cycle
    fan_overrun_s: float = 30.0      # keep fan running after compressor stops
    mode_change_off_s: float = 180.0 # wait before switching cool<->heat

    # Safety limits
    freeze_trip_c: float = 1.0       # evaporator coil too cold -> stop compressor
    freeze_clear_c: float = 8.0
    coil_overtemp_c: float = 65.0    # condenser/coil too hot -> stop
    coil_overtemp_clear_c: float = 50.0
    room_temp_valid: tuple = (-10.0, 60.0)
    sensor_timeout_s: float = 30.0   # no valid reading for this long -> fault

    # Fan
    fan_speeds: int = 3              # 1..3 (0 = off)
    fan_pwm_min: int = 30            # % duty when speed 1 (if PWM fan)

    # PID-free proportional fan scheduling thresholds (deg C of error)
    fan_med_error: float = 1.5
    fan_high_error: float = 3.0

    # Timers
    loop_interval_s: float = 1.0

    def validate(self) -> None:
        if not self.setpoint_min < self.setpoint_max:
            raise ValueError("setpoint_min must be < setpoint_max")
        if not self.setpoint_min <= self.setpoint_default <= self.setpoint_max:
            raise ValueError("setpoint_default outside limits")
        if self.hysteresis <= 0:
            raise ValueError("hysteresis must be > 0")
        if self.freeze_clear_c <= self.freeze_trip_c:
            raise ValueError("freeze_clear_c must be > freeze_trip_c")
        if self.coil_overtemp_clear_c >= self.coil_overtemp_c:
            raise ValueError("coil_overtemp_clear_c must be < coil_overtemp_c")
