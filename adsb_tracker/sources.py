"""무료 ADS-B 데이터 소스와 자동 전환.

- adsb.lol, adsb.fi : 키 없음, 좌표 + 반경(최대 250해리) 조회, 군용기 목록 제공
- OpenSky Network   : 키 없이 사각형 범위 조회 가능, 하루 호출 한도가 작음 (넓은 화면 전용)
"""
import json
import math
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .net import Net

MAX_RADIUS_NM = 250
MAX_CIRCLES = 9          # 화면이 넓으면 원 여러 개로 나눠 조회, 이 개수를 넘으면 OpenSky 사용
CIRCLE_SPACING_NM = 350  # 반경 250 원이 빈틈 없이 덮는 간격 (250 * sqrt2)

# 순서 = 우선순위.
# adsb.fi : 초당 1회 제한만 있음 → 주력
# adsb.lol: IP당 하루 500회 제한 (x-ratelimit 헤더) → 5초마다 쓰면 1시간도 못 감. 예비용
READSB_SOURCES = {
    "adsb.fi": {
        "point": "https://opendata.adsb.fi/api/v2/lat/{lat:.4f}/lon/{lon:.4f}/dist/{r}",
        "mil": "https://opendata.adsb.fi/api/v2/mil",
    },
    "adsb.lol": {
        "point": "https://api.adsb.lol/v2/point/{lat:.4f}/{lon:.4f}/{r}",
        "mil": "https://api.adsb.lol/v2/mil",
    },
}
# 전 세계 비상 스쿼크 감시: 한 번에 스쿼크 하나만 됨 (쉼표로 여러 개 넣으면 400)
SQK_URL = "https://opendata.adsb.fi/api/v2/sqk/{sq}"
# 같은 소스에 연달아 보낼 때 최소 간격(초). adsb.fi 는 초당 1회
MIN_GAP = {"adsb.fi": 1.15, "adsb.lol": 1.0, "OpenSky": 5.0}
OPENSKY_FALLBACK_MAX_DEG2 = 100  # 화면이 이보다 좁을 때만 OpenSky 를 마지막 예비로 (작을수록 크레딧 적게 씀)
OPENSKY_URL = ("https://opensky-network.org/api/states/all"
               "?lamin={s:.3f}&lomin={w:.3f}&lamax={n:.3f}&lomax={e:.3f}")


def cooldown_after(status: int, hdrs: dict) -> float:
    """실패 뒤 그 소스를 얼마나 쉬게 할지(초). 서버가 알려주는 값(Retry-After, x-ratelimit-reset)을 우선."""
    def num(v):
        try:
            return float(str(v).split(",")[0].strip())
        except (TypeError, ValueError):
            return None

    ra = num(hdrs.get("retry-after"))
    if ra is None:
        ra = num(hdrs.get("x-rate-limit-retry-after-seconds"))  # OpenSky: 크레딧 다 쓰면 이 헤더로 알려 줌
    if ra is not None and ra > 0:
        return min(ra, 86400)
    if status == 429:
        reset = num(hdrs.get("x-ratelimit-reset"))
        remaining = num(hdrs.get("x-ratelimit-remaining"))
        if reset is not None and reset > 0 and (remaining is None or remaining <= 0):
            return min(reset, 86400)  # adsb.lol: 하루 한도 다 씀 → 풀릴 때까지
        return 10  # 초당 제한(adsb.fi 등): 잠깐만 쉬면 됨
    return 20  # 서버 오류, 시간 초과 등


OPENSKY_TOKEN_URL = "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"


class OpenSkyAuth:
    """OpenSky 계정(API 클라이언트) 로그인. 계정이 있으면 하루 4000크레딧(익명 400)에 5초 단위 데이터.
    client_id + client_secret 으로 토큰(30분짜리)을 받아 'Authorization: Bearer' 로 붙임.
    계정이 없거나 로그인에 실패하면 익명으로 그냥 보냄."""

    def __init__(self):
        self.client_id = ""
        self.client_secret = ""
        self._token = ""
        self._exp = 0.0
        self._waiting = []      # 토큰 받는 중에 들어온 요청들
        self._fail_until = 0.0  # 로그인 실패하면 잠시 익명으로
        self.error = ""         # 마지막 로그인 오류 (설정 창, 상태 표시용)

    @property
    def enabled(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def active(self) -> bool:
        """지금 계정으로 쓰고 있는지 (한도 계산용)."""
        return self.enabled and not self.error

    def set_credentials(self, cid: str, secret: str):
        cid, secret = (cid or "").strip(), (secret or "").strip()
        if (cid, secret) != (self.client_id, self.client_secret):
            self.client_id, self.client_secret = cid, secret
            self._token, self._exp, self._fail_until, self.error = "", 0.0, 0.0, ""

    def invalidate(self):
        self._token, self._exp = "", 0.0

    def headers(self, cb):
        """cb(헤더 dict). 토큰이 필요하면 받아 온 다음에 부름."""
        base = {"Accept": "application/json"}
        now = time.time()
        if not self.enabled or now < self._fail_until:
            cb(base)
            return
        if self._token and now < self._exp:
            cb({**base, "Authorization": f"Bearer {self._token}"})
            return
        self._waiting.append(cb)
        if len(self._waiting) > 1:
            return  # 이미 받는 중
        self.request_token(None)

    def request_token(self, on_result):
        """토큰 받기. on_result(성공여부, 메시지) — 설정 창의 '확인' 버튼용으로도 씀."""
        from urllib.parse import urlencode
        body = urlencode({"grant_type": "client_credentials", "client_id": self.client_id,
                          "client_secret": self.client_secret}).encode()

        def done(status, data, err, hdrs=None):
            ok, msg = False, ""
            if status == 200 and data:
                try:
                    j = json.loads(data)
                    self._token = j["access_token"]
                    self._exp = time.time() + float(j.get("expires_in") or 1800) - 60
                    ok, self.error = True, ""
                except (ValueError, KeyError):
                    msg = "응답을 읽을 수 없음"
            elif status in (400, 401):
                msg = "client_id 또는 secret 이 틀렸어요"
            else:
                msg = f"로그인 서버 응답 없음 ({status or err})"
            if not ok:
                self.invalidate()
                self.error = msg
                self._fail_until = time.time() + (3600 if status in (400, 401) else 120)
            waiting, self._waiting = self._waiting, []
            h = {"Accept": "application/json"}
            if ok:
                h["Authorization"] = f"Bearer {self._token}"
            for cb in waiting:
                cb(dict(h))
            if on_result:
                on_result(ok, msg)

        Net.instance().get(OPENSKY_TOKEN_URL, done, timeout_ms=20000, with_headers=True, post=body)


def _first(*vals):
    for v in vals:
        if v is not None:
            return v
    return None


def parse_readsb(data: bytes) -> list[dict]:
    j = json.loads(data)
    out = []
    srv_now = j.get("now")  # 응답 시각 (adsb.fi 는 초, adsb.lol 은 밀리초)
    if isinstance(srv_now, (int, float)) and srv_now > 1e11:
        srv_now /= 1000.0
    if not isinstance(srv_now, (int, float)) or srv_now <= 0:
        srv_now = None
    for a in j.get("ac") or j.get("aircraft") or []:
        lat, lon = a.get("lat"), a.get("lon")
        seen_pos = a.get("seen_pos")
        if lat is None or lon is None:
            lp = a.get("lastPosition") or {}
            lat, lon = lp.get("lat"), lp.get("lon")
            seen_pos = lp.get("seen_pos")  # 마지막으로 알던 위치는 나이도 거기 따로 있음 (없으면 0초로 보면 안 됨)
            if seen_pos is None:
                continue
        seen_pos = float(seen_pos or 0)
        if lat is None or lon is None or not a.get("hex"):
            continue
        alt_baro = a.get("alt_baro")
        ground = alt_baro == "ground"
        if ground:
            alt = 0
        elif isinstance(alt_baro, (int, float)):
            alt = int(alt_baro)
        else:
            g = a.get("alt_geom")
            alt = int(g) if isinstance(g, (int, float)) else None
        out.append({
            "hex": a["hex"].lower().lstrip("~"),
            "flight": (a.get("flight") or "").replace("@", "").strip(),  # @ = 모르는 글자
            "reg": a.get("r") or "",
            "type": a.get("t") or "",
            "desc": a.get("desc") or "",
            "lat": float(lat),
            "lon": float(lon),
            "alt": alt,
            "ground": ground,
            "gs": a.get("gs"),
            "track": _first(a.get("track"), a.get("true_heading"), a.get("mag_heading")),
            "vrate": _first(a.get("baro_rate"), a.get("geom_rate")),
            "squawk": a.get("squawk") or "",  # 없으면 "" → 이전 값 지움 (끝난 7700이 남지 않게)
            "emergency": a.get("emergency") or "none",
            "military": bool((a.get("dbFlags") or 0) & 1),
            "category": a.get("category") or "",
            "pos_age": seen_pos,  # 위치를 받은 지 몇 초 됐는지
            "srv_now": srv_now,
            "pos_time": srv_now - seen_pos if srv_now else None,
            "track_rate": a.get("track_rate"),  # 선회율(도/초), 있을 때만
            "pos_src": a.get("type") or "",  # adsb_icao, mlat, tisb... (움직임 분석용. MLAT 은 위치가 흔들림)
        })
    return out


def parse_opensky(data: bytes) -> list[dict]:
    j = json.loads(data)
    out = []
    for s in j.get("states") or []:
        try:
            lon, lat = s[5], s[6]
            if lat is None or lon is None:
                continue
            ground = bool(s[8])
            baro, geo = s[7], s[13]
            alt_m = _first(baro, geo)
            alt = 0 if ground else (int(alt_m * 3.28084) if alt_m is not None else None)
            out.append({
                "hex": (s[0] or "").lower(),
                "flight": (s[1] or "").strip(),
                "reg": "", "type": "", "desc": "",
                "lat": float(lat), "lon": float(lon),
                "alt": alt, "ground": ground,
                "gs": s[9] * 1.94384 if s[9] is not None else None,
                "track": s[10],
                "vrate": s[11] * 196.85 if s[11] is not None else None,
                "squawk": s[14],  # OpenSky 는 자주 비어 옴 → None 이면 기존 값 유지
                "emergency": "none",
                "military": False,
                "category": "",
                # 위치를 받은 지 몇 초 됐는지 (추정 이동에 씀)
                # time_position 이 없으면 15초 넘게 위치가 안 온 것 (last_contact 는 아무 메시지 시각이라 위치 시각으로 못 씀)
                "pos_age": (max(0.0, float(j.get("time") or 0) - float(s[3])) if s[3] and j.get("time")
                            else 15.0),
                "srv_now": j.get("time"),
                "pos_time": s[3],
            })
        except (IndexError, TypeError, ValueError):
            continue
    return out


def circle_grid(s, w, n, e):
    """화면 사각형을 반경 250해리 원들로 덮는 중심 좌표 목록."""
    lat_step = CIRCLE_SPACING_NM / 60.0
    rows = max(1, math.ceil((n - s) / lat_step))
    centers = []
    for i in range(rows):
        lat = s + (i + 0.5) * (n - s) / rows
        coslat = max(0.05, math.cos(math.radians(lat)))
        lon_step = CIRCLE_SPACING_NM / (60.0 * coslat)
        cols = max(1, math.ceil((e - w) / lon_step))
        for k in range(cols):
            lon = w + (k + 0.5) * (e - w) / cols
            centers.append((lat, ((lon + 180) % 360) - 180))
        if len(centers) > MAX_CIRCLES:
            break
    return centers


class Fetcher(QObject):
    """현재 화면에 맞는 조회 방법을 고르고, 실패하면 다른 소스로 자동 전환."""
    finished = Signal(list, str)   # 비행기 목록, 설명
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.busy = False
        self.cooldown: dict[str, float] = {}
        self._last_req: dict[str, float] = {}
        self._jobs = []
        self._items = []
        self._notes = []
        self._ok_jobs = 0
        self._sources_used = set()
        self.opensky = OpenSkyAuth()

    # view: dict(center=(lat, lon), bbox=(s, w, n, e), radius_nm, military, world)
    def fetch(self, view: dict):
        if self.busy:
            return
        self.busy = True
        self._items, self._notes, self._ok_jobs = [], [], 0
        self._sources_used = set()
        lat, lon = view["center"]
        s, w, n, e = view["bbox"]
        names = list(READSB_SOURCES)

        jobs = []
        if view.get("military"):
            jobs.append([(nm, READSB_SOURCES[nm]["mil"], parse_readsb) for nm in names])
            self._notes.append("군용기 전 세계")
        elif view["radius_nm"] <= MAX_RADIUS_NM:
            r = max(5, math.ceil(view["radius_nm"]))
            cands = [(nm, READSB_SOURCES[nm]["point"].format(lat=lat, lon=lon, r=r), parse_readsb)
                     for nm in names]
            # 둘 다 막혔을 때 마지막 예비: OpenSky (화면 범위가 작으면 1~2크레딧)
            if (n - s) * (e - w) <= OPENSKY_FALLBACK_MAX_DEG2:
                cands.append(("OpenSky", OPENSKY_URL.format(s=max(-90, s), w=max(-180, w), n=min(90, n),
                                                            e=min(180, e)), parse_opensky))
            jobs.append(cands)
        else:
            centers = [] if view.get("world") else circle_grid(s, w, n, e)
            if 0 < len(centers) <= MAX_CIRCLES:
                for clat, clon in centers:  # adsb.lol 은 하루 한도가 작아서 늘 예비로
                    jobs.append([(nm, READSB_SOURCES[nm]["point"].format(lat=clat, lon=clon, r=MAX_RADIUS_NM),
                                  parse_readsb) for nm in names])
            else:
                if view.get("world") or e - w >= 359:
                    w2, e2 = -180.0, 180.0
                else:
                    w2, e2 = max(-180.0, w), min(180.0, e)
                cands = [("OpenSky", OPENSKY_URL.format(s=max(-90, s), w=w2, n=min(90, n), e=e2), parse_opensky)]
                # OpenSky가 막히면 화면 중심 250해리라도 보여줌
                cands += [(nm, READSB_SOURCES[nm]["point"].format(lat=lat, lon=lon, r=MAX_RADIUS_NM), parse_readsb)
                          for nm in names]
                jobs.append(cands)
        self._jobs = jobs
        self._total_jobs = len(jobs)
        self._next_job()

    def _next_job(self):
        if not self._jobs:
            self._done()
            return
        cands = self._jobs.pop(0)
        self._try(cands, 0)

    def _try(self, cands, idx):
        now = time.time()
        while idx < len(cands) and self.cooldown.get(cands[idx][0], 0) > now:
            idx += 1
        if idx >= len(cands):
            self._after_job()
            return
        name, url, parser = cands[idx]
        # 같은 소스에 너무 빨리 연달아 보내면 429 → 간격 맞춰 기다렸다 보냄
        wait = self._last_req.get(name, 0) + MIN_GAP.get(name, 1.0) - now
        if wait > 0:
            QTimer.singleShot(int(wait * 1000) + 20, lambda: self._try(cands, idx))
            return
        self._last_req[name] = now

        def done(status, data, err, hdrs=None):
            if status == 200 and data:
                try:
                    items = parser(data)
                except Exception as ex:
                    self.cooldown[name] = time.time() + 15
                    self._notes.append(f"{name} 응답 오류")
                    print("parse error", name, ex)
                    self._try(cands, idx + 1)
                    return
                for it in items:
                    it["src"] = name  # 소스별 시계 차이 계산용
                self._items.extend(items)
                self._ok_jobs += 1
                self._sources_used.add(name)
                if name != "OpenSky" and cands[0][0] == "OpenSky":
                    self._notes.append("넓은 범위 한도 초과 → 화면 중심 250해리만 표시 (확대하면 전부 보임)")
                self._after_job()
            else:
                if name == "OpenSky" and status == 401:
                    self.opensky.invalidate()  # 토큰 만료 → 다음 번에 새로 받음
                wait = cooldown_after(status, hdrs or {})
                self.cooldown[name] = time.time() + wait
                if wait >= 600:
                    until = time.strftime("%H:%M", time.localtime(time.time() + wait))
                    self._notes.append(f"{name} 오늘 호출 한도 다 씀 ({until}까지 쉼)")
                else:
                    self._notes.append(f"{name} 실패({status or err})")
                self._try(cands, idx + 1)

        if name == "OpenSky":
            self.opensky.headers(lambda h: Net.instance().get(url, done, headers=h, with_headers=True))
        else:
            Net.instance().get(url, done, headers={"Accept": "application/json"}, with_headers=True)

    def _after_job(self):
        if self._jobs:
            QTimer.singleShot(50, self._next_job)  # 소스별 간격은 _try 에서 맞춤
        else:
            self._done()

    def snapshot(self, on_done):
        """전 세계 비행기를 한 번에 (OpenSky /states/all, 익명 하루 400크레딧 중 4크레딧).
        화면 조회와 따로 돌고, on_done(items 또는 None, 메모)."""
        now = time.time()
        if self.cooldown.get("OpenSky", 0) > now:
            on_done(None, "OpenSky 쉬는 중")
            return
        if now - self._last_req.get("OpenSky", 0) < MIN_GAP["OpenSky"]:
            on_done(None, "OpenSky 방금 씀")
            return
        self._last_req["OpenSky"] = now

        def done(status, data, err, hdrs=None):
            if status == 200 and data:
                try:
                    on_done(parse_opensky(data), "")
                    return
                except Exception as ex:
                    print("snapshot parse error", ex)
                    self.cooldown["OpenSky"] = time.time() + 60
                    on_done(None, "응답 오류")
                    return
            if status == 401:
                self.opensky.invalidate()
            self.cooldown["OpenSky"] = time.time() + cooldown_after(status, hdrs or {})
            on_done(None, f"실패({status or err})")

        self.opensky.headers(lambda h: Net.instance().get("https://opensky-network.org/api/states/all", done,
                                                          headers=h, timeout_ms=60000, with_headers=True))

    def squawk_scan(self, sq: str, on_done):
        """전 세계에서 스쿼크 sq 를 켠 비행기만 (adsb.fi /v2/sqk). 화면 조회와 따로 돌고 on_done(items 또는 None, 메모).
        adsb.fi 만 씀: adsb.lol 은 하루 500회라 5초마다 쓰면 화면 조회 예비분까지 다 써 버림."""
        name = "adsb.fi"
        now = time.time()
        if self.cooldown.get(name, 0) > now:
            on_done(None, "adsb.fi 쉬는 중")
            return
        wait = self._last_req.get(name, 0) + MIN_GAP[name] - now  # 화면 조회와 같은 간격 규칙 (초당 1회)
        if wait > 0:
            QTimer.singleShot(int(wait * 1000) + 20, lambda: self.squawk_scan(sq, on_done))
            return
        self._last_req[name] = now

        def done(status, data, err, hdrs=None):
            if status == 200 and data:
                try:
                    items = parse_readsb(data)
                except Exception as ex:
                    print("squawk parse error", ex)
                    on_done(None, "응답 오류")
                    return
                for it in items:
                    it["src"] = name
                on_done(items, "")
                return
            if status == 429:  # 서버가 쉬라고 하면 화면 조회도 같이 쉬어야 함
                self.cooldown[name] = time.time() + cooldown_after(status, hdrs or {})
            on_done(None, f"실패({status or err})")

        Net.instance().get(SQK_URL.format(sq=sq), done, headers={"Accept": "application/json"}, with_headers=True)

    def _done(self):
        self.busy = False
        if self._ok_jobs == 0:
            self.failed.emit(" / ".join(self._notes) or "모든 소스 실패")
            return
        used = sorted(self._sources_used)
        if "OpenSky" in used:
            if self.opensky.active:
                used[used.index("OpenSky")] = "OpenSky(계정)"
            elif self.opensky.enabled and self.opensky.error:
                self._notes.append(f"OpenSky 로그인 안 됨({self.opensky.error}) → 익명으로 받음")
        desc = ", ".join(used)
        if self._total_jobs > 1:
            desc += f" ({self._ok_jobs}/{self._total_jobs}구역)"
        # 다른 소스로 넘어가 성공했으면 '실패' 메모는 숨김
        notes = [x for x in self._notes if "실패" not in x or self._ok_jobs < self._total_jobs]
        if notes:
            desc += " | " + "; ".join(dict.fromkeys(notes))
        # 여러 구역이 겹치면 같은 비행기가 중복됨 → hex 기준으로 합침
        merged = {}
        for it in self._items:
            merged[it["hex"]] = it
        self.finished.emit(list(merged.values()), desc)
