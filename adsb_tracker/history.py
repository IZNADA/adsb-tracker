"""선택한 비행기의 지난 항적 (앱이 처음 잡기 전 경로) 받아오기.

1) adsb.lol 전체 항적 파일 (웹 지도가 쓰는 파일, 점이 촘촘함). 하루치가 들어 있어 이번 비행 구간만 잘라 씀
2) 실패하면 OpenSky /tracks/all (이번 비행만, 점이 듬성듬성)
결과: on_done([(lat, lon, alt_ft, unix_time), ...])  시간순. 못 받으면 빈 목록.
"""
import json

from .net import Net

LOL_URL = "https://globe.adsb.lol/data/traces/{l2}/trace_full_{hex}.json"
OS_URL = "https://opensky-network.org/api/tracks/all?icao24={hex}&time=0"
LEG_GAP = 30 * 60  # 점 사이가 이보다 비면 다른 비행으로 봄


def parse_lol(data: bytes) -> list:
    j = json.loads(data)
    base = float(j.get("timestamp") or 0)
    tr = j.get("trace") or []
    # 이번 비행 시작점: '새 구간' 표시(flags & 2) 또는 30분 넘는 공백 중 마지막
    start = 0
    for i, q in enumerate(tr):
        flags = q[6] if len(q) > 6 and isinstance(q[6], int) else 0
        if flags & 2 or (i and q[0] - tr[i - 1][0] > LEG_GAP):
            start = i
    out = []
    for q in tr[start:]:
        lat, lon, alt = q[1], q[2], q[3]
        if lat is None or lon is None:
            continue
        alt = 0 if alt == "ground" else (alt if isinstance(alt, (int, float)) else None)
        out.append((float(lat), float(lon), alt, base + float(q[0])))
    return out


def parse_opensky(data: bytes) -> list:
    j = json.loads(data)
    out = []
    for q in j.get("path") or []:
        t, lat, lon, alt_m = q[0], q[1], q[2], q[3]
        if lat is None or lon is None:
            continue
        alt = round(alt_m * 3.28084) if alt_m is not None else None
        if len(q) > 5 and q[5]:
            alt = 0
        out.append((float(lat), float(lon), alt, float(t)))
    return out


def fetch(hex_: str, on_done, opensky_auth=None):
    hex_ = hex_.lower()

    def try_opensky():
        def done(status, data, err, *_):
            pts = []
            if status == 200 and not err:
                try:
                    pts = parse_opensky(data)
                except (ValueError, TypeError, IndexError, KeyError):
                    pts = []
            on_done(pts)

        url = OS_URL.format(hex=hex_)
        if opensky_auth is not None:
            opensky_auth.headers(lambda h: Net.instance().get(url, done, headers=h, timeout_ms=20000))
        else:
            Net.instance().get(url, done, timeout_ms=20000)

    def lol_done(status, data, err):
        pts = []
        if status == 200 and not err:
            try:
                pts = parse_lol(data)
            except (ValueError, TypeError, IndexError, KeyError):
                pts = []
        if len(pts) >= 2:
            on_done(pts)
        else:
            try_opensky()

    if hex_.startswith("~") or len(hex_) < 2:
        on_done([])
        return
    Net.instance().get(LOL_URL.format(l2=hex_[-2:], hex=hex_), lol_done, timeout_ms=20000,
                       user_agent="Mozilla/5.0", headers={"Referer": "https://adsb.lol/"})


def merge(ac, pts: list, maxlen: int):
    """받은 지난 항적 중 지금 항적보다 앞선 점만 앞에 붙임."""
    from collections import deque
    first = ac.trail[0][3] if ac.trail else float("inf")
    old = [p for p in pts if p[3] < first - 1]
    if not old:
        return 0
    ac.trail = deque(old + list(ac.trail), maxlen=maxlen)  # 넘치면 가장 오래된 점부터 버림
    return len(old)
