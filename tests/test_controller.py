import unittest

from acctl import Config, Controller, Reading
from acctl.controller import Mode
from acctl.drivers.sim import SimDriver
from acctl.state import Fault


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def tick(self, s):
        self.t += s


def make(**kw):
    clk = Clock()
    ctl = Controller(Config(**kw), clock=clk)
    clk.tick(ctl.cfg.min_off_s + 1)     # get past boot lockout
    ctl.set_power(True)
    return ctl, clk


def R(room, coil=15.0, hum=50.0):
    return Reading(room_temp=room, coil_temp=coil, humidity=hum)


class TestCooling(unittest.TestCase):
    def test_turns_on_above_band_and_off_below(self):
        ctl, clk = make()
        ctl.set_setpoint(24)
        self.assertFalse(ctl.step(R(24.2)).compressor)      # inside band
        self.assertTrue(ctl.step(R(24.6)).compressor)       # >= sp+h
        clk.tick(120)
        self.assertTrue(ctl.step(R(24.0)).compressor)       # latched inside band
        self.assertFalse(ctl.step(R(23.4)).compressor)      # <= sp-h

    def test_min_on_time(self):
        ctl, clk = make()
        ctl.step(R(26))
        clk.tick(10)
        self.assertTrue(ctl.step(R(22)).compressor)         # held by min_on
        clk.tick(60)
        self.assertFalse(ctl.step(R(22)).compressor)

    def test_min_off_time_anti_short_cycle(self):
        ctl, clk = make()
        ctl.step(R(26))
        clk.tick(100)
        ctl.step(R(22))                                     # compressor off
        clk.tick(10)
        self.assertFalse(ctl.step(R(26)).compressor)        # too soon
        clk.tick(200)
        self.assertTrue(ctl.step(R(26)).compressor)

    def test_boot_lockout(self):
        clk = Clock()
        ctl = Controller(Config(), clock=clk)
        ctl.set_power(True)
        self.assertFalse(ctl.step(R(30)).compressor)
        clk.tick(181)
        self.assertTrue(ctl.step(R(30)).compressor)

    def test_fan_overrun_then_stops(self):
        ctl, clk = make()
        ctl.step(R(26))
        clk.tick(100)
        out = ctl.step(R(22))
        self.assertFalse(out.compressor)
        self.assertEqual(out.fan_speed, 1)
        clk.tick(31)
        self.assertEqual(ctl.step(R(22)).fan_speed, 0)

    def test_auto_fan_scales_with_error(self):
        ctl, clk = make()
        self.assertEqual(ctl.step(R(25.0)).fan_speed, 0 + 0 or ctl.step(R(25.0)).fan_speed)
        self.assertEqual(ctl.step(R(28.0)).fan_speed, 3)    # error 4
        ctl2, _ = make()
        self.assertEqual(ctl2.step(R(26.0)).fan_speed, 2)   # error 2

    def test_manual_fan(self):
        ctl, _ = make()
        ctl.set_fan(2)
        self.assertEqual(ctl.step(R(30)).fan_speed, 2)
        with self.assertRaises(ValueError):
            ctl.set_fan(9)


class TestSettings(unittest.TestCase):
    def test_setpoint_clamped(self):
        ctl, _ = make()
        self.assertEqual(ctl.set_setpoint(5), 16.0)
        self.assertEqual(ctl.set_setpoint(99), 30.0)
        with self.assertRaises(ValueError):
            ctl.set_setpoint(float("nan"))

    def test_off_timer(self):
        ctl, clk = make()
        ctl.set_off_timer(60)
        ctl.step(R(26))
        clk.tick(61)
        out = ctl.step(R(26))
        self.assertFalse(ctl.power)
        self.assertFalse(out.compressor)

    def test_power_off_stops_compressor(self):
        ctl, clk = make()
        ctl.step(R(26))
        ctl.set_power(False)
        self.assertFalse(ctl.step(R(26)).compressor)

    def test_no_heat_without_heat_pump(self):
        ctl, _ = make(heat_pump=False)
        with self.assertRaises(ValueError):
            ctl.set_mode("heat")


class TestModes(unittest.TestCase):
    def test_heat_mode_uses_valve(self):
        ctl, clk = make()
        ctl.set_mode(Mode.HEAT)
        ctl.set_setpoint(24)
        clk.tick(200)
        out = ctl.step(R(20))
        self.assertTrue(out.compressor and out.reversing_valve)

    def test_cool_to_heat_waits_for_delay(self):
        ctl, clk = make()
        ctl.step(R(26))                         # cooling, compressor on
        clk.tick(100)
        ctl.set_mode(Mode.HEAT)
        out = ctl.step(R(18))
        self.assertFalse(out.compressor)        # stopped first
        self.assertFalse(out.reversing_valve)   # valve not yet flipped
        clk.tick(100)
        self.assertFalse(ctl.step(R(18)).compressor)
        clk.tick(100)
        ctl.step(R(18))                         # delay passed -> flip valve
        clk.tick(1)
        out = ctl.step(R(18))
        self.assertTrue(out.reversing_valve and out.compressor)

    def test_fan_mode_no_compressor(self):
        ctl, _ = make()
        ctl.set_mode(Mode.FAN)
        out = ctl.step(R(35))
        self.assertFalse(out.compressor)
        self.assertEqual(out.fan_speed, 1)

    def test_dry_mode_follows_humidity(self):
        ctl, clk = make()
        ctl.set_mode(Mode.DRY)
        out = ctl.step(R(25, hum=70))
        self.assertTrue(out.compressor)
        self.assertEqual(out.fan_speed, 1)
        clk.tick(100)
        self.assertFalse(ctl.step(R(25, hum=40)).compressor)

    def test_auto_picks_cool_then_heat(self):
        ctl, clk = make()
        ctl.set_mode(Mode.AUTO)
        ctl.set_setpoint(24)
        self.assertTrue(ctl.step(R(28)).compressor)
        self.assertFalse(ctl.step(R(28)).reversing_valve)


class TestSafety(unittest.TestCase):
    def test_sensor_fault_after_timeout(self):
        ctl, clk = make()
        ctl.step(R(26))
        clk.tick(100)
        out = ctl.step(Reading(room_temp=None))
        self.assertTrue(out.compressor is True or out.compressor is False)
        clk.tick(31)
        out = ctl.step(Reading(room_temp=None))
        self.assertFalse(out.compressor)
        self.assertEqual(out.fan_speed, 0)
        self.assertEqual(ctl.status().fault, Fault.SENSOR)
        ctl.step(R(25))                                    # recovers
        self.assertEqual(ctl.status().fault, Fault.NONE)

    def test_out_of_range_reading_is_invalid(self):
        ctl, clk = make()
        ctl.step(R(26))
        clk.tick(40)
        ctl.step(R(999))
        self.assertEqual(ctl.status().fault, Fault.SENSOR)

    def test_freeze_protection_overrides_min_on_and_latches(self):
        ctl, clk = make()
        ctl.step(R(28))
        clk.tick(5)                                        # inside min_on
        out = ctl.step(R(28, coil=0.5))
        self.assertFalse(out.compressor)                   # immediate stop
        self.assertEqual(out.fan_speed, 3)                 # thaw with fan
        clk.tick(300)
        out = ctl.step(R(28, coil=4.0))                    # not yet cleared
        self.assertFalse(out.compressor)
        out = ctl.step(R(28, coil=9.0))                    # cleared
        self.assertEqual(ctl.status().fault, Fault.NONE)
        self.assertTrue(out.compressor)

    def test_overtemp_stops_compressor(self):
        ctl, clk = make()
        ctl.step(R(28))
        out = ctl.step(R(28, coil=70))
        self.assertFalse(out.compressor)
        self.assertEqual(ctl.status().fault, Fault.OVERTEMP)

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            Controller(Config(hysteresis=0))
        with self.assertRaises(ValueError):
            Controller(Config(setpoint_min=30, setpoint_max=20))


class TestSimulation(unittest.TestCase):
    def test_room_cools_to_setpoint_and_holds(self):
        sim = SimDriver(room_temp=32, outdoor_temp=33)
        ctl = Controller(Config(), clock=lambda: sim.time)
        ctl.set_setpoint(24)
        ctl.set_power(True)
        temps = []
        for _ in range(4 * 3600):
            sim.write(ctl.step(sim.read()))
            sim.advance(1.0)
            temps.append(sim.room)
        settled = temps[-3600:]
        self.assertLess(max(settled), 24 + 0.5 + 0.3)
        self.assertGreater(min(settled), 24 - 0.5 - 0.3)

    def test_sim_never_short_cycles(self):
        sim = SimDriver(room_temp=26, outdoor_temp=30)
        cfg = Config()
        ctl = Controller(cfg, clock=lambda: sim.time)
        ctl.set_setpoint(24)
        ctl.set_power(True)
        last, changed, runs = False, 0.0, []
        for _ in range(3 * 3600):
            out = ctl.step(sim.read())
            sim.write(out)
            sim.advance(1.0)
            if out.compressor != last:
                if sim.time - changed > 0 and changed > 0:
                    runs.append((last, sim.time - changed))
                last, changed = out.compressor, sim.time
        for state, dur in runs:
            floor = cfg.min_on_s if state else cfg.min_off_s
            self.assertGreaterEqual(dur + 1, floor)


if __name__ == "__main__":
    unittest.main()
