"""노선, 공항, 항공사: vradarserver standing-data (CC0, https://github.com/vradarserver/standing-data).

- 필요한 파일만 받아서 앱 데이터 폴더에 캐시 (항공사 1개, 노선은 항공사별, 공항은 ICAO 앞 2글자별).
- 하루 1번 갱신. 인터넷이 없거나 GitHub가 막혀도 앱은 정상 (예전 캐시 또는 "노선 정보 없음").
- 노선이 비행기 위치와 맞는지 tar1090 / adsb.lol 방식으로 검사 (plausible).
"""
import csv
import io
import math
import os
import re
import time

from PySide6.QtCore import QObject, Signal

from .geo import EARTH_NM, haversine_nm
from .net import Net

BASE = "https://raw.githubusercontent.com/vradarserver/standing-data/main"
SOURCE_TEXT = "노선, 공항, 항공사: vradarserver standing-data (CC0)"
MAX_AGE = 24 * 3600
_CS = re.compile(r"^([A-Z]{3})0*(\d+)([A-Z]*)$")


# ---------------- 순수 함수 (Qt 없이 테스트 가능) ----------------
def split_callsign(cs: str):
    """'KAL012' → ('KAL', 'KAL12'). 형식이 안 맞으면 (None, None)."""
    m = _CS.match((cs or "").strip().upper())
    if not m:
        return None, None
    code, num, suf = m.groups()
    return code, f"{code}{num}{suf}"


def route_path(code: str) -> str:
    return f"routes/schema-01/{code[0]}/{code}-all.csv"


def airport_path(icao: str) -> str:
    return f"airports/schema-01/{icao[0]}/{icao[:2]}.csv"


AIRLINES_PATH = "airlines/schema-01/airlines.csv"


def _rows(data: bytes):
    return csv.DictReader(io.StringIO(data.decode("utf-8-sig", "replace")))


def parse_routes(data: bytes) -> dict:
    """{정규화된 편명: [ICAO 공항 코드...]}"""
    out = {}
    for r in _rows(data):
        _, key = split_callsign(r.get("Callsign", ""))
        codes = [c for c in (r.get("AirportCodes") or "").split("-") if c]
        if key and len(codes) >= 2:
            out[key] = codes
    return out


def parse_airports(data: bytes) -> dict:
    out = {}
    for r in _rows(data):
        try:
            lat, lon = float(r["Latitude"]), float(r["Longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        a = {"icao_code": r.get("ICAO") or r.get("Code") or "", "iata_code": r.get("IATA") or "",
             "name": r.get("Name") or "", "municipality": r.get("Location") or "",
             "country_iso_name": r.get("CountryISO2") or "", "latitude": lat, "longitude": lon}
        out[(r.get("Code") or a["icao_code"]).upper()] = a
    return out


def parse_airlines(data: bytes) -> dict:
    """ICAO 3글자 → {name, icao, iata}"""
    out = {}
    for r in _rows(data):
        icao = (r.get("ICAO") or "").upper()
        if len(icao) == 3:
            out[icao] = {"name": r.get("Name") or "", "icao": icao, "iata": r.get("IATA") or ""}
    return out


def _xtrack_nm(lat, lon, a, b):
    """구간 a→b 대원 경로와의 거리 (구간 밖이면 None)."""
    d13 = haversine_nm(a["latitude"], a["longitude"], lat, lon) / EARTH_NM
    d12 = haversine_nm(a["latitude"], a["longitude"], b["latitude"], b["longitude"]) / EARTH_NM
    if d12 < 1e-6:
        return None

    def brg(la1, lo1, la2, lo2):
        p1, p2, dl = math.radians(la1), math.radians(la2), math.radians(lo2 - lo1)
        return math.atan2(math.sin(dl) * math.cos(p2), math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl))

    t13 = brg(a["latitude"], a["longitude"], lat, lon)
    t12 = brg(a["latitude"], a["longitude"], b["latitude"], b["longitude"])
    xt = math.asin(max(-1.0, min(1.0, math.sin(d13) * math.sin(t13 - t12))))
    at = math.acos(max(-1.0, min(1.0, math.cos(d13) / max(1e-12, math.cos(xt)))))
    if math.cos(t13 - t12) < 0 or at > d12:
        return None
    return abs(xt) * EARTH_NM


def plausible(lat, lon, airports: list) -> bool:
    """tar1090 / adsb.lol 방식: 어느 한 구간이라도
    출발 공항에서 50해리 또는 구간 길이 20% 이내이거나, 경로 선에서 그만큼 이내면 맞는 노선."""
    if lat is None or lon is None:
        return True  # 위치를 모르면 판단 보류
    pts = [a for a in airports if a]
    for a, b in zip(pts, pts[1:]):
        leg = haversine_nm(a["latitude"], a["longitude"], b["latitude"], b["longitude"])
        lim = max(50.0, 0.2 * leg)
        if haversine_nm(lat, lon, a["latitude"], a["longitude"]) <= lim:
            return True
        if haversine_nm(lat, lon, b["latitude"], b["longitude"]) <= 50.0:
            return True
        xt = _xtrack_nm(lat, lon, a, b)
        if xt is not None and xt <= lim:
            return True
    return False


# ---------------- 캐시 + 비동기 받기 ----------------
class StandingData(QObject):
    """파일 단위로 받아 캐시. ready(path) 는 받기가 끝나면(실패 포함) 나감."""
    ready = Signal(str)

    def __init__(self, cache_dir: str, parent=None):
        super().__init__(parent)
        self.cache_dir = cache_dir
        self._mem = {}        # path → 파싱 결과
        self._pending = set()
        self._failed_at = {}  # path → 실패 시각 (10분 동안 다시 안 받음)

    def _file(self, path):
        return os.path.join(self.cache_dir, *path.split("/"))

    def get(self, path, parser):
        """있으면 파싱 결과, 받는 중이면 None. 오래됐으면 예전 것을 주면서 뒤에서 갱신."""
        f = self._file(path)
        fresh = os.path.exists(f) and time.time() - os.path.getmtime(f) < MAX_AGE
        if path not in self._mem and os.path.exists(f):
            try:
                with open(f, "rb") as fh:
                    self._mem[path] = parser(fh.read())
            except OSError:
                pass
        if not fresh:
            self._fetch(path, parser)
        return self._mem.get(path)

    def is_pending(self, path):
        return path in self._pending

    def _fetch(self, path, parser):
        if path in self._pending or time.time() - self._failed_at.get(path, 0) < 600:
            return
        self._pending.add(path)

        def done(status, data, err):
            self._pending.discard(path)
            f = self._file(path)
            if status == 200 and data:
                try:
                    os.makedirs(os.path.dirname(f), exist_ok=True)
                    with open(f, "wb") as fh:
                        fh.write(data)
                except OSError:
                    pass
                self._mem[path] = parser(data)
            elif status == 404:  # 이 항공사 노선 파일이 없음 → 빈 표로 캐시
                try:
                    os.makedirs(os.path.dirname(f), exist_ok=True)
                    open(f, "wb").close()
                except OSError:
                    pass
                self._mem[path] = parser(b"")
            else:
                self._failed_at[path] = time.time()
            self.ready.emit(path)

        Net.instance().get(f"{BASE}/{path}", done, timeout_ms=20000)

    # ----- 편의 -----
    def airline(self, callsign):
        code, _ = split_callsign(callsign)
        if not code:
            return None
        t = self.get(AIRLINES_PATH, parse_airlines)
        return (t or {}).get(code)

    def route(self, callsign):
        """(상태, 정보). 상태: 'pending' | 'none' | 'ok'.
        정보 = {'airports': [공항 dict 또는 None...], 'codes': [...]}"""
        code, key = split_callsign(callsign)
        if not code:
            return "none", None
        rp = route_path(code)
        routes = self.get(rp, parse_routes)
        if routes is None:
            return ("pending" if self.is_pending(rp) else "none"), None
        codes = routes.get(key)
        if not codes:
            return "none", None
        aps, waiting = [], False
        for c in codes:
            ap = airport_path(c)
            t = self.get(ap, parse_airports)
            if t is None and self.is_pending(ap):
                waiting = True
            aps.append((t or {}).get(c.upper()))
        if waiting:
            return "pending", None
        return "ok", {"codes": codes, "airports": aps}
