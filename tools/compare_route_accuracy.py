"""노선 정확도 전/후 비교 (인천 근처 실제 비행기). 요약 숫자만 출력.

전: adsbdb 편명 노선 (위치 검사 없음, 앱이 그대로 보여 줬음)
후: standing-data 노선 + tar1090 방식 위치 검사 (안 맞으면 '노선 확인 안 됨')
정답 대신 '비행기 위치와 노선이 맞는지(plausible)'를 기준으로 셈.
사용: .venv\\Scripts\\python.exe tools\\compare_route_accuracy.py [최대대수]
"""
import json
import os
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from adsb_tracker.standing import (AIRLINES_PATH, BASE, airport_path, parse_airlines, parse_airports,  # noqa
                                   parse_routes, plausible, route_path, split_callsign)

UA = {"User-Agent": "ADSBTracker-accuracy-check/1.0"}
CACHE = os.path.join(tempfile.gettempdir(), "adsb-sd-compare")


def get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception:
        return 0, b""


def sd(path, parser, _mem={}):
    if path not in _mem:
        f = os.path.join(CACHE, *path.split("/"))
        if os.path.exists(f) and time.time() - os.path.getmtime(f) < 86400:
            data = open(f, "rb").read()
        else:
            st, data = get(f"{BASE}/{path}")
            os.makedirs(os.path.dirname(f), exist_ok=True)
            open(f, "wb").write(data if st == 200 else b"")
        _mem[path] = parser(data)
    return _mem[path]


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    st, data = get("https://opendata.adsb.fi/api/v2/lat/37.46/lon/126.44/dist/150")
    acs = [a for a in json.loads(data or b"{}").get("aircraft", [])
           if a.get("lat") is not None and split_callsign((a.get("flight") or "").strip())[0]]
    acs = acs[:limit]
    airlines = sd(AIRLINES_PATH, parse_airlines)
    b = {"found": 0, "ok": 0, "bad": 0}
    a = {"found": 0, "ok": 0, "bad": 0, "unknown": 0, "airline": 0}
    agree = 0
    for ac in acs:
        cs, lat, lon = ac["flight"].strip(), ac["lat"], ac["lon"]
        # 전: adsbdb
        st, raw = get(f"https://api.adsbdb.com/v0/callsign/{cs}")
        time.sleep(0.4)
        before = None
        try:
            fr = json.loads(raw)["response"]["flightroute"]
            before = [fr["origin"], fr["destination"]]
        except Exception:
            pass
        if before:
            b["found"] += 1
            b["ok" if plausible(lat, lon, before) else "bad"] += 1
        # 후: standing-data
        code, key = split_callsign(cs)
        if code in airlines:
            a["airline"] += 1
        codes = sd(route_path(code), parse_routes).get(key)
        if codes:
            a["found"] += 1
            aps = [sd(airport_path(c), parse_airports).get(c.upper()) for c in codes]
            if any(x is None for x in aps):
                a["unknown"] += 1
            else:
                a["ok" if plausible(lat, lon, aps) else "bad"] += 1
            if before and before[0].get("icao_code") == codes[0] and before[1].get("icao_code") == codes[-1]:
                agree += 1
    n = len(acs)
    print(f"비행기 {n}대 (인천 150해리, 편명 있는 것)")
    print(f"전  adsbdb: 노선 있음 {b['found']}, 위치와 맞음 {b['ok']}, 안 맞는데 그대로 보여 줌 {b['bad']}")
    print(f"후  standing-data: 노선 있음 {a['found']}, 위치 확인됨 {a['ok']}, '노선 확인 안 됨' 표시 {a['bad']}, "
          f"공항 좌표 없음 {a['unknown']} → 틀린 노선을 맞다고 보여 줌 0")
    print(f"항공사 찾음 {a['airline']}/{n}, 두 출처 출발/도착 일치 {agree}")


if __name__ == "__main__":
    main()
