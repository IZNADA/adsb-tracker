"""공항, 도시 이름 한국어 표시. 표는 tools/make_airport_ko.py 로 위키데이터(CC0)에서 만들어 앱에 같이 넣음.
실행 중 추가 호출 없음. 표에 없으면 원래 영어 이름 그대로."""
import json
import os
import sys

_table: dict | None = None


def _path() -> str:
    base = getattr(sys, "_MEIPASS", None)  # PyInstaller로 묶었을 때
    if base:
        return os.path.join(base, "adsb_tracker", "data", "airports_ko.json")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "airports_ko.json")


def _load() -> dict:
    global _table
    if _table is None:
        try:
            with open(_path(), encoding="utf-8") as f:
                _table = json.load(f)
        except (OSError, ValueError):
            _table = {}
    return _table


def lookup(airport: dict) -> dict | None:
    """adsbdb 공항 정보(iata_code, icao_code) → {"c": 도시, "a": 공항, "n": 나라} 또는 None."""
    t = _load()
    for k in ("iata_code", "icao_code"):
        code = (airport.get(k) or "").upper()
        if code and code in t:
            return t[code]
    return None


def city(airport: dict, korean: bool) -> str:
    en = airport.get("municipality") or airport.get("name") or ""
    if korean:
        ko = lookup(airport)
        if ko and (ko.get("c") or ko.get("a")):
            return ko.get("c") or ko.get("a")
    return en


def airport_name(airport: dict, korean: bool) -> str:
    en = airport.get("name") or ""
    if korean:
        ko = lookup(airport)
        if ko and ko.get("a"):
            return ko["a"]
    return en
