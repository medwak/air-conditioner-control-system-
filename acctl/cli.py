"""Command line runner:  python -m acctl --sim --mode cool --set 24"""
import argparse
import json
import signal
import sys
import time

from .config import Config
from .controller import Controller, Mode
from .drivers.sim import SimDriver


def build_driver(args):
    if args.sim:
        return SimDriver(room_temp=args.room, outdoor_temp=args.outdoor)
    from .drivers.rpi import RPiDriver
    return RPiDriver(use_dht=args.dht)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="acctl", description="Air conditioner controller")
    p.add_argument("--sim", action="store_true", help="use the thermal simulator")
    p.add_argument("--dht", action="store_true", help="read humidity from a DHT22 (Pi)")
    p.add_argument("--mode", choices=[m.value for m in Mode], default="cool")
    p.add_argument("--set", type=float, default=24.0, dest="setpoint")
    p.add_argument("--fan", default="auto", help="auto or 1..3")
    p.add_argument("--swing", action="store_true")
    p.add_argument("--timer-min", type=float, help="auto power-off after N minutes")
    p.add_argument("--room", type=float, default=31.0, help="sim start room temp")
    p.add_argument("--outdoor", type=float, default=33.0, help="sim outdoor temp")
    p.add_argument("--speedup", type=float, default=60.0,
                   help="sim seconds simulated per real second")
    p.add_argument("--duration", type=float, default=0, help="stop after N real seconds")
    p.add_argument("--json", action="store_true", help="print status as JSON lines")
    args = p.parse_args(argv)

    cfg = Config()
    driver = build_driver(args)

    # In simulation the controller runs on simulated time so timers/lockouts
    # behave realistically at speed.
    sim = driver if args.sim else None
    clock = (lambda: sim.time) if sim else time.monotonic
    ctl = Controller(cfg, clock=clock)
    ctl.set_mode(args.mode)
    ctl.set_setpoint(args.setpoint)
    ctl.set_fan(args.fan if args.fan == "auto" else int(args.fan))
    ctl.set_swing(args.swing)
    if args.timer_min:
        ctl.set_off_timer(args.timer_min * 60)
    ctl.set_power(True)

    stop = {"flag": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))

    start = time.monotonic()
    step = cfg.loop_interval_s
    try:
        while not stop["flag"]:
            out = ctl.step(driver.read())
            driver.write(out)
            st = ctl.status()
            if args.json:
                print(json.dumps({"t": clock(), "room": st.room_temp, "mode": st.mode,
                                  "set": st.setpoint, "compressor": out.compressor,
                                  "fan": out.fan_speed, "fault": st.fault.value}))
            else:
                room = f"{st.room_temp:5.2f}" if st.room_temp is not None else " n/a "
                print(f"t={clock():7.0f}s room={room}C set={st.setpoint:4.1f}C "
                      f"{st.mode:<4} comp={'ON ' if out.compressor else 'off'} "
                      f"fan={out.fan_speed} fault={st.fault.value}")
            if args.duration and time.monotonic() - start >= args.duration:
                break
            if sim:
                sim.advance(step)
                time.sleep(step / args.speedup)
            else:
                time.sleep(step)
    finally:
        ctl.set_power(False)
        driver.write(ctl.step(driver.read()))   # one last pass: everything off
        driver.close()                           # outputs forced OFF
    return 0


if __name__ == "__main__":
    sys.exit(main())
