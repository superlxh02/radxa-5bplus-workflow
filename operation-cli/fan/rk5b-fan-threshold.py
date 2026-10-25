#!/usr/bin/python3
"""Set only the verified ROCK 5B+ fan trip; preserve throttling/critical trips."""
from pathlib import Path
import sys
import time

restore = sys.argv[1:] == ['--restore']
if sys.argv[1:] not in ([], ['--restore']):
    raise SystemExit('usage: rk5b-fan-threshold.py [--restore]')
target = '60000' if restore else '50000'
for attempt in range(40):
    zones = [p for p in Path('/sys/class/thermal').glob('thermal_zone*')
             if (p/'type').read_text().strip() == 'soc-thermal']
    if zones:
        break
    time.sleep(.5)
else:
    raise SystemExit('soc-thermal not found; no settings changed')
zone = zones[0]
if (zone/'trip_point_0_type').read_text().strip() != 'passive':
    raise SystemExit('unexpected trip type; no settings changed')
fan_bound = False
for trip in zone.glob('cdev*_trip_point'):
    if trip.read_text().strip() != '0':
        continue
    device = zone / trip.name.removesuffix('_trip_point')
    if (device/'type').read_text().strip() == 'pwm-fan':
        fan_bound = True
if not fan_bound:
    raise SystemExit('trip 0 is not bound to pwm-fan; no settings changed')
protected = {p.name:p.read_text().strip() for p in zone.glob('trip_point_*_temp')
             if p.name != 'trip_point_0_temp'}
(zone/'policy').write_text('step_wise')
(zone/'trip_point_0_temp').write_text(target)
assert (zone/'trip_point_0_temp').read_text().strip() == target
assert protected == {name:(zone/name).read_text().strip() for name in protected}
print(f'{zone.name}: step_wise, fan trip {int(target)/1000:.0f} C; other trips preserved')
