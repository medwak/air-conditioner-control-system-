# acctl - electric air conditioner control system

Python controller for a split / window / heat-pump air conditioner, with a thermal
simulator for testing and a Raspberry Pi driver for real hardware.

## Features
- Modes: cool, heat (reversing valve), fan, dry (humidity), auto
- Setpoint clamping, hysteresis band, auto / manual 3-speed fan, louver swing, off-timer
- Compressor protection: minimum on/off times (anti-short-cycle), boot lockout,
  fan overrun, delay before reversing valve changes
- Safety: sensor fault shutdown, coil freeze protection (fan thaws coil), coil over-temperature
- Hardware abstraction: `SimDriver` (no hardware) and `RPiDriver` (relays + DS18B20 + DHT22)

## Run
    python -m acctl --sim --mode cool --set 24 --speedup 600 --duration 10
    python -m acctl --mode cool --set 24 --fan auto        # on a Raspberry Pi
    python -m unittest discover -s tests -t .              # tests

## Hardware (see acctl/drivers/rpi.py)
Drive the compressor through a correctly rated contactor/SSR, never directly from
a GPIO pin. Mains wiring must be done by a qualified electrician. Keep the unit's
own hardware protections (pressure switches, thermal fuse) in place; this software
is an additional layer, not a replacement.

## Layout
    acctl/config.py      settings and limits
    acctl/controller.py  control logic and safety
    acctl/drivers/       base, sim, rpi
    acctl/cli.py         command line runner
    tests/               23 unit and simulation tests
