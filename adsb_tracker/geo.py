"""좌표 계산 (웹 메르카토르, 거리)."""
import math

TILE = 256
EARTH_NM = 3440.065
MAX_LAT = 85.05112878


def world_size(zoom: float) -> float:
    return TILE * (2.0 ** zoom)


def lonlat_to_world(lon: float, lat: float, zoom: float):
    s = world_size(zoom)
    lat = max(min(lat, MAX_LAT), -MAX_LAT)
    x = (lon + 180.0) / 360.0 * s
    sl = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + sl) / (1 - sl)) / (4 * math.pi)) * s
    return x, y


def world_to_lonlat(x: float, y: float, zoom: float):
    s = world_size(zoom)
    lon = x / s * 360.0 - 180.0
    n = math.pi - 2.0 * math.pi * y / s
    lat = math.degrees(math.atan(math.sinh(n)))
    return lon, lat


def normalize_lon(lon: float) -> float:
    return ((lon + 180.0) % 360.0) - 180.0


def haversine_nm(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_NM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1, lon1, lat2, lon2) -> float:
    """1에서 2로 가는 처음 방위 (0=북, 시계 방향)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360
