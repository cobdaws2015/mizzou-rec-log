#!/usr/bin/env python3
"""Write tests/fixtures/edge.json: records built to trip up a port of collect.py.

Covers every count/capacity pair up to 400 (so pct rounding is checked on every
realistic ratio, ties included), plus odd fields: zero and missing capacity,
nulls, commas and quotes in names, 0-3 digit fractions, an offset timestamp,
an unparseable one, and rows either side of a month boundary.
"""

import json
from pathlib import Path

out = []
loc = 100000
for cap in range(1, 401):
    for count in range(0, cap + 1):
        loc += 1
        out.append({
            "LocationId": loc,
            "LastUpdatedDateAndTime": f"2026-12-0{1 + loc % 7}T{loc % 24:02d}:{loc % 60:02d}:0{loc % 10}.{loc % 1000}",
            "LastCount": count,
            "TotalCapacity": cap,
            "LocationName": "Ratio",
            "FacilityName": "Grid",
            "IsClosed": loc % 5 == 0,
        })

odd = [
    {"LocationId": 1, "LastUpdatedDateAndTime": "2026-11-30T23:59:59", "LastCount": 4, "TotalCapacity": 0},
    {"LocationId": 2, "LastUpdatedDateAndTime": "2026-12-01T00:00:00.1", "LastCount": None, "TotalCapacity": None},
    {"LocationId": 3, "LastUpdatedDateAndTime": " 2026-12-01T00:00:00.12 ", "LastCount": 7, "TotalCapacity": 9,
     "LocationName": 'Court "A", north', "FacilityName": "Gym, Main"},
    {"LocationId": 4, "LastUpdatedDateAndTime": "2026-12-01T06:00:00-06:00", "LastCount": 3, "TotalCapacity": 7,
     "LocationName": None, "FacilityName": None, "IsClosed": None},
    {"LocationId": 5, "LastUpdatedDateAndTime": "not a date", "LastCount": 1, "TotalCapacity": 1},
    {"LocationId": 6, "LastUpdatedDateAndTime": "", "LastCount": 1, "TotalCapacity": 1},
    {"LocationId": 7, "LastCount": 1, "TotalCapacity": 1},
    {"LocationId": 8, "LastUpdatedDateAndTime": "2026-12-07T13:55:11.3", "LastCount": 12, "TotalCapacity": 130,
     "LocationName": "Café · lounge", "FacilityName": "Multi\nline", "IsClosed": False},
    {"LocationId": 9, "LastUpdatedDateAndTime": "2027-01-01T00:00:00.999", "LastCount": 0, "TotalCapacity": 50},
]
out = odd + out

path = Path(__file__).parent / "fixtures" / "edge.json"
path.write_text(json.dumps(out))
print(f"{len(out)} records -> {path}")
