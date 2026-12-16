"""지도 공항 레이어용 표 만들기: adsb_tracker/data/airports_major.json

vradarserver standing-data(CC0) 전체 zip을 한 번 받아, 노선에 자주 나오는 공항만 뽑음.
노선 수 = 그 공항이 들어간 편명 노선 수 (공항 크기 대신 씀). 개발할 때만 돌림, 앱은 결과 파일만 씀.
사용: .venv\\Scripts\\python.exe tools\\make_airports_major.py
"""
import csv
import io
import json
import os
import sys
import urllib.request
import zipfile
from collections import Counter

URL = "https://codeload.github.com/vradarserver/standing-data/zip/refs/heads/main"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "adsb_tracker", "data",
                   "airports_major.json")
MIN_ROUTES = 20


def rows(z, name):
    return csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig", "replace")))


def main():
    req = urllib.request.Request(URL, headers={"User-Agent": "ADSBTracker-dev/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        z = zipfile.ZipFile(io.BytesIO(r.read()))
    count = Counter()
    for n in z.namelist():
        if "/routes/schema-01/" in n and n.endswith(".csv"):
            for r in rows(z, n):
                for c in set((r.get("AirportCodes") or "").split("-")):
                    if c:
                        count[c.upper()] += 1
    out = []
    for n in z.namelist():
        if "/airports/schema-01/" in n and n.endswith(".csv"):
            for r in rows(z, n):
                code = (r.get("Code") or "").upper()
                k = count.get(code, 0)
                if k >= MIN_ROUTES:
                    try:
                        out.append([code, r.get("IATA") or "", round(float(r["Latitude"]), 4),
                                    round(float(r["Longitude"]), 4), k])
                    except (TypeError, ValueError):
                        pass
    out.sort(key=lambda a: -a[4])
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"source": "vradarserver standing-data (CC0)",
                   "fields": ["icao", "iata", "lat", "lon", "routes"], "airports": out}, f,
                  separators=(",", ":"))
    print(f"공항 {len(out)}개 저장, {os.path.getsize(OUT) // 1024} KB")


if __name__ == "__main__":
    sys.exit(main())
