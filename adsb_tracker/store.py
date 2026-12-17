"""비행기 상태와 지나온 경로 보관, 비상 스쿼크 감지."""
import math
import os
import time
from collections import deque
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

from .geo import haversine_nm

EMERGENCY_SQUAWKS = {
    "7500": "납치 (7500)",
    "7600": "무선 고장 (7600)",
    "7700": "비상 (7700)",
}
EMERGENCY_NAMES = {
    "general": "일반 비상", "lifeguard": "환자 이송", "minfuel": "연료 부족",
    "nordo": "무선 고장", "unlawful": "불법 간섭", "downed": "추락 신호",
}
TRAIL_MAX = 3000
EXTRAPOLATE_MAX = 60.0  # 이 시간(초)보다 오래 새 위치가 없으면 더 밀지 않고 멈춤
EXTRAPOLATE_MAX_HIGH = 120.0  # 1만 ft 위 순항 중이면 방향이 잘 안 바뀌어서 더 오래 밀어도 됨 (수신 범위 가장자리 끊김 대비)
HIGH_ALT_FT = 10000
JUMP_M = 3 * 1852       # 화면과 새 위치 차이가 이보다 크면 속도 조절로는 못 메움 → 미끄러지듯 옮김 (순간이동으로 셈)
GLIDE_SEC = 1.5         # 그 옮기는 시간
GLIDE_MAX_M = 150 * 1852  # 이보다 멀면 (다른 비행기와 hex 겹침 등) 그냥 바로 옮김
MLAT_CORR_MIN_SEC, MLAT_CROSS_SEC = 6.0, 4.0  # MLAT 위치는 수십~수백 m 흔들려서 더 천천히 메움
SNAPSHOT_MAX_AGE = 600.0  # 전 세계 미리보기는 10분까지만 보여 줌 (그 뒤엔 위치가 너무 틀어짐)


TURN_WINDOW = 15.0      # 선회 중이면 이 시간까지만 휘어서 추정 (그 뒤는 직진)

# ---------- 움직임 방식 ----------
# 화면에 그리는 시각 = 지금 - 지연. 그 시각이 받은 위치 두 개 사이면 이어서(보간), 마지막 위치보다 뒤면 추정.
#  A: 지연 0 → 항상 지금 위치를 추정 (Flightradar24 방식)
#  B: 지연 = 새로고침 + 3초 → 거의 항상 받은 위치 사이를 이음. 추정이 없어서 튀지 않지만 그만큼 늦게 보임
#  C: 짧은 지연(기본 2초) → 위치 시각이 흔들리는 걸 흡수하고, 모자라면 추정
MOTION_MODES = {"a": "A 실시간 추정", "b": "B 지연 보간 (기본)", "c": "C 짧은 지연 + 추정"}
B_EXTRA_DELAY = 3.0
CLOCK_CREEP = 0.01      # 서버 시계 차이 추정이 1초에 늘어날 수 있는 양
CORR_MAX_DEV = 0.15     # 새 위치와 화면 차이를 메우는 동안 화면 속도 변화는 실제 속도의 ±15% 까지 (가능하면)
CORR_HARD_DEV = 0.8     # 차이가 아주 커도 ±80% 는 안 넘김 (뒤로 가거나 두 배로 튀지 않게)
CORR_MIN_SEC, CORR_MAX_SEC = 4.0, 10.0  # 작은 차이도 최소 4초에 걸쳐 메움 (속도 변화가 눈에 안 띄게)
CROSS_SEC = 2.0         # 옆으로 벗어난 차이는 이 시간 안에 맞춤 (보통 몇 m 라 안 보임)
M_PER_DEG = 60 * 1852.0
KT = 0.514444           # 노트 → m/s


def _smooth(k: float) -> float:
    return k * k * (3 - 2 * k)


def _hermite(f0, f1, tr, ground):
    """받은 위치 두 개 사이를 곡선으로 이음. 양 끝의 속도와 방향을 맞춰서 위치를 지날 때 꺾이지 않게.
    f = (시각, 위도, 경도, 속도kt, 방향). 속도가 실제 거리와 너무 안 맞으면(시각이 틀린 위치) 직선으로."""
    t0, la0, lo0, g0, k0 = f0
    t1, la1, lo1, g1, k1 = f1
    T = max(1e-3, t1 - t0)
    s = min(1.0, max(0.0, (tr - t0) / T))
    coslat = max(0.05, math.cos(math.radians(la0)))
    dn = (la1 - la0) * M_PER_DEG
    de = ((lo1 - lo0 + 540) % 360 - 180) * M_PER_DEG * coslat
    chord = math.hypot(dn, de)
    ok = (not ground and g0 and g1 and k0 is not None and k1 is not None and T <= 60 and chord > 1
          and 0.5 <= chord / (0.5 * (g0 + g1) * KT * T) <= 1.5)
    if ok:
        v0n, v0e = g0 * KT * math.cos(math.radians(k0)), g0 * KT * math.sin(math.radians(k0))
        v1n, v1e = g1 * KT * math.cos(math.radians(k1)), g1 * KT * math.sin(math.radians(k1))
        h10, h01, h11 = s ** 3 - 2 * s * s + s, -2 * s ** 3 + 3 * s * s, s ** 3 - s * s
        n = h10 * T * v0n + h01 * dn + h11 * T * v1n
        e = h10 * T * v0e + h01 * de + h11 * T * v1e
        d10, d01, d11 = 3 * s * s - 4 * s + 1, -6 * s * s + 6 * s, 3 * s * s - 2 * s
        vn = d10 * T * v0n + d01 * dn + d11 * T * v1n
        ve = d10 * T * v0e + d01 * de + d11 * T * v1e
        trk = math.degrees(math.atan2(ve, vn)) % 360
    else:
        n, e = dn * s, de * s
        trk = math.degrees(math.atan2(de, dn)) % 360 if chord > 1 else k1
    return la0 + n / M_PER_DEG, ((lo0 + e / (M_PER_DEG * coslat) + 180) % 360) - 180, trk


def extrapolate(lat, lon, gs, track, dt, turn_rate=0.0):
    """위치 + 속도(노트) x 시간(초) → 추정 위치. turn_rate(도/초)가 있으면 앞 15초는 휘어서."""
    coslat = max(0.05, math.cos(math.radians(lat)))
    nm_per_s = gs / 3600.0
    if turn_rate:
        tt = min(dt, TURN_WINDOW)
        # 선회 구간: 평균 방향(중간 시점 방향)으로 이동 = 원호를 현으로 근사
        hdg = track + turn_rate * tt / 2
        d = nm_per_s * tt / 60.0
        lat += d * math.cos(math.radians(hdg))
        lon += d * math.sin(math.radians(hdg)) / coslat
        track, dt = track + turn_rate * tt, dt - tt
    if dt > 0:
        d = nm_per_s * dt / 60.0  # 해리 → 위도(도)
        rad = math.radians(track)
        lat += d * math.cos(rad)
        lon += d * math.sin(rad) / coslat
    return max(-85.0, min(85.0, lat)), ((lon + 180) % 360) - 180


@dataclass
class Aircraft:
    hex: str
    flight: str = ""
    reg: str = ""
    type: str = ""
    desc: str = ""
    lat: float = 0.0
    lon: float = 0.0
    alt: int | None = None
    ground: bool = False
    gs: float | None = None
    track: float | None = None
    vrate: float | None = None
    squawk: str = ""
    emergency: str = "none"
    # 비상 확인: 같은 비상 신호를 두 번 받아야(다른 데이터, 2초 이상 간격) 확정. 스쿼크 돌리다 잠깐 거치는 7500 등 거름
    emer_seen: str = ""
    emer_seen_t: float = 0.0
    emer_ok: str = ""
    military: bool = False
    category: str = ""
    source: str = ""
    first_seen: float = 0.0
    last_seen: float = 0.0
    fix_lat: float = 0.0   # 실제로 받은 마지막 위치
    fix_lon: float = 0.0
    fix_time: float = 0.0
    fix_track: float | None = None  # 그 위치를 받았을 때 방향 (선회율 계산용)
    turn_rate: float = 0.0          # 도/초, + 는 오른쪽
    fixes: deque = field(default_factory=lambda: deque(maxlen=12))  # 최근 받은 위치 (시각, 위도, 경도, 속도, 방향)
    disp_track: float | None = None  # 화면에 그리는 방향 (보간 중이면 곡선 방향)
    t_lat: float = 0.0              # 보정 전 계산 위치 (분석 화면용)
    t_lon: float = 0.0
    interp: bool | None = False     # 받은 위치 사이를 잇는 중이면 True, 추정 중이면 False, 첫 위치 전 대기면 None
    corr: tuple | None = None       # 화면과 새 위치 차이 메우기 (진행방향 m, 옆 m, 걸리는 초, 시작 시각, 방향, 옆 메우는 초)
    glide_until: float = 0.0        # 먼 거리를 미끄러지듯 옮기는 중이면 끝나는 시각 (그동안 속도 측정에서 뺌)
    mlat: bool = False              # 마지막 위치가 MLAT (여러 수신기 시간차로 계산, ADS-B 보다 흔들림)
    an_prev: tuple | None = None    # 화면 속도 측정용 직전 화면 위치
    trail: deque = field(default_factory=lambda: deque(maxlen=TRAIL_MAX))

    @property
    def label(self) -> str:
        return self.flight or self.reg or self.hex.upper()

    def emergency_text(self, raw=False) -> str | None:
        """비상 설명. 기본은 확인된 것만 (raw=True면 이번에 받은 값 그대로)."""
        t = None
        if self.squawk in EMERGENCY_SQUAWKS:
            t = EMERGENCY_SQUAWKS[self.squawk]
        elif self.emergency and self.emergency != "none":
            t = EMERGENCY_NAMES.get(self.emergency, self.emergency)
        if raw or not t:
            return t
        return t if t == self.emer_ok else None


class AircraftStore(QObject):
    updated = Signal()
    emergency = Signal(object)  # Aircraft

    def __init__(self, parent=None):
        super().__init__(parent)
        self.aircraft: dict[str, Aircraft] = {}
        self.snapshot: list[tuple] = []   # (hex, lat, lon, alt, gs, track, 위치시각, 편명)
        self.snapshot_time = 0.0
        self.stale_sec = 90
        self._alerted: dict[str, str] = {}
        self._clock: dict[str, tuple] = {}  # 소스별 (내 시계 - 서버 시계, 마지막 갱신 시각)
        self.mode = "b"   # 기본. 상업 사이트와 비교해 B 가 비슷하거나 조금 빨랐음 (실제 쓰는 값은 MainWindow 가 설정에서 넣음)
        self.delay = 8.0
        # 움직임 분석 기록 (보기 → 움직임 분석, 파일 → 움직임 분석 CSV)
        self.events: deque = deque(maxlen=50000)   # 새 위치가 올 때마다 1줄
        self.samples: deque = deque(maxlen=60000)  # 화면 속도 측정 (비행기마다 0.2초 이상 간격)
        self.jumps: deque = deque(maxlen=5000)     # 3해리 넘게 벌어져 미끄러지듯 옮긴 것 (시각, hex, 거리m, 방식, 지연, 위치 간격)
        self._stats_cache = (0.0, None)

    def ingest(self, items: list[dict], source: str) -> list[Aircraft]:
        """새 데이터 반영. 위치가 바뀐 비행기 목록을 돌려줌 (기록 저장용)."""
        now = time.time()
        moved = []
        for d in items:
            h = d["hex"]
            ac = self.aircraft.get(h)
            if ac is None:
                ac = Aircraft(hex=h, first_seen=now)
                self.aircraft[h] = ac
            for k in ("flight", "reg", "type", "desc"):
                v = d.get(k)
                if v:  # OpenSky처럼 정보가 비어 있는 소스가 기존 값을 지우지 않게
                    setattr(ac, k, v)
            # 스쿼크: readsb 는 없으면 "" 로 줌 → 지움 (끝난 7700이 계속 남지 않게). OpenSky 는 None → 유지
            if d.get("squawk") is not None:
                ac.squawk = d["squawk"]
            for k in ("alt", "gs", "track", "vrate"):
                v = d.get(k)
                if v is not None:
                    setattr(ac, k, v)
            ac.ground = d.get("ground", False)
            ac.emergency = d.get("emergency") or "none"
            ac.military = ac.military or d.get("military", False)
            ac.category = d.get("category") or ac.category
            ac.source = source
            ac.last_seen = now
            if self._update_fix(ac, d, now, source):
                ac.trail.append((ac.fix_lat, ac.fix_lon, ac.alt, ac.fix_time))  # 위치 시각 (항적을 화면 시각까지만 그림)
                moved.append(ac)
            self._check_emergency(ac)

        # 높이 순항 중인 비행기는 수신 범위 가장자리에서 잠깐 끊겨도 추정 한도(120초)까지는 남겨 둠
        for h in [h for h, a in self.aircraft.items()
                  if now - a.last_seen > max(self.stale_sec, self.extrapolate_max(a))]:
            del self.aircraft[h]
            self._alerted.pop(h, None)
        self.advance(now)  # 받은 위치가 몇 초 전 것이면 지금 위치로 맞춰서 보여 줌
        self.updated.emit()
        return moved

    # ---------- 전 세계 미리보기 (앱 켤 때 한 번 받아 두는 것) ----------
    def set_snapshot(self, items: list[dict], now: float | None = None):
        """지도를 다른 지역으로 옮겼을 때 새 데이터가 오기 전까지 흐리게 보여 줄 전 세계 비행기."""
        now = now or time.time()
        snap = []
        for d in items:
            if d.get("ground"):
                continue  # 지상 비행기는 미리보기에서 뺌 (공항에 겹쳐서 지저분함)
            snap.append((d["hex"], d["lat"], d["lon"], d.get("alt"), d.get("gs"), d.get("track"),
                         now - min(float(d.get("pos_age") or 0), 120.0), d.get("flight") or ""))
        self.snapshot = snap
        self.snapshot_time = now

    def snapshot_age(self, now: float | None = None) -> float:
        if not self.snapshot:
            return float("inf")
        return (now or time.time()) - self.snapshot_time

    def _fix_clock(self, d: dict, now: float) -> float:
        """받은 위치가 '내 컴퓨터 시각'으로 언제 것인지.
        서버가 알려 준 시각(응답 시각, 위치 시각)을 쓰고, 서버와 내 시계 차이는 소스별로 추정.
        캐시된 옛 응답이 와도 시계 차이는 가장 최신 응답 기준(최솟값)으로 잡아서 속지 않음."""
        src, srv_now, pos_time = d.get("src") or "", d.get("srv_now"), d.get("pos_time")
        if srv_now and pos_time:
            off_new = now - float(srv_now)
            prev = self._clock.get(src)
            if prev is None or prev[1] == now:
                off = off_new if prev is None else min(prev[0], off_new)
            else:
                # 가장 빨리 온 응답 기준. 시계가 실제로 바뀐 경우를 위해 1초에 0.01초씩만 늘어나게 허용
                # (예전엔 응답마다 0.2초씩 늘어서 위치 시각이 흔들림 → 화면이 앞뒤로 출렁이던 원인 중 하나)
                off = min(prev[0] + CLOCK_CREEP * max(0.0, now - prev[1]), off_new)
            self._clock[src] = (off, now)
            return min(now, float(pos_time) + off)
        return now - min(float(d.get("pos_age") or 0), 60.0)

    def _update_fix(self, ac: Aircraft, d: dict, now: float, source: str = "") -> bool:
        """새 위치 반영. 화면 위치는 튀지 않게, 차이를 속도 조절로 천천히 메움. 위치가 새로 바뀌었으면 True."""
        t = self._fix_clock(d, now)
        same_pos = abs(ac.fix_lat - d["lat"]) < 1e-6 and abs(ac.fix_lon - d["lon"]) < 1e-6
        if ac.fix_time > 0 and (t <= ac.fix_time + 0.05 or same_pos):
            return False  # 이미 가진 것과 같거나 더 옛날 위치 (캐시된 응답 등) → 무시해야 뒤로 안 튐
        had_fix = ac.fix_time > 0 and now - ac.fix_time < 120
        old_lat = old_lon = None
        if had_fix:
            self._place(ac, now)  # 새 위치를 넣기 직전, 지금 이 순간 화면 위치
            old_lat, old_lon = ac.lat, ac.lon
        prev_t, prev_lat, prev_lon = ac.fix_time, ac.fix_lat, ac.fix_lon
        # 선회 중이면 다음 위치도 휘어지게: 서버가 준 선회율, 없으면 이전 방향과 비교해서
        rate = d.get("track_rate")
        if rate is None and had_fix and ac.fix_track is not None and ac.track is not None:
            gap = t - ac.fix_time
            if 2 <= gap <= 60:
                rate = ((ac.track - ac.fix_track + 540) % 360 - 180) / gap
        rate = float(rate or 0.0)
        ac.turn_rate = max(-4.0, min(4.0, rate)) if abs(rate) >= 0.15 else 0.0
        ac.fix_lat, ac.fix_lon, ac.fix_time, ac.fix_track = d["lat"], d["lon"], t, ac.track
        ac.mlat = "mlat" in (d.get("pos_src") or "")
        if not had_fix:
            ac.fixes.clear()
        ac.fixes.append((t, d["lat"], d["lon"], ac.gs, ac.track))
        along = cross = None
        if had_fix and not ac.ground:
            along, cross, jump = self._set_correction(ac, old_lat, old_lon, now)
            if jump is not None:
                self.jumps.append((now, ac.hex, jump, self.mode, self.delay, t - prev_t))
        else:
            ac.corr = None
            self._place(ac, now)
        # 분석 기록: 빠르게 나는 비행기만 (지상, 저속은 오차 의미가 다름)
        if had_fix and not ac.ground and ac.gs and ac.gs >= 80:
            gap = t - prev_t
            chord = haversine_nm(prev_lat, prev_lon, d["lat"], d["lon"]) * 1852
            ratio = chord / (ac.gs * KT * gap) if gap > 0.5 else None
            self.events.append((now, ac.hex, ac.flight, self.mode, self.delay, now - t, gap, along, cross,
                                ac.gs, ratio, d.get("pos_src") or "", source))
        return True

    # ---------- 화면 위치 계산 ----------
    def _truth(self, ac: Aircraft, tr: float):
        """화면 시각 tr 의 위치 (보정 전). 받은 위치 사이면 곡선으로 잇고, 마지막 위치보다 뒤면 추정.
        돌려주는 값: 위도, 경도, 방향, 보간 중인지."""
        fx = ac.fixes
        if not fx:
            return ac.fix_lat, ac.fix_lon, ac.track, False
        last = fx[-1]
        if tr >= last[0]:
            dt = min(tr - last[0], self.extrapolate_max(ac))
            gs = last[3] if last[3] is not None else ac.gs
            trk = last[4] if last[4] is not None else ac.track
            if ac.ground or not gs or trk is None or dt <= 0:
                return last[1], last[2], trk, False
            lat, lon = extrapolate(last[1], last[2], gs, trk, dt, ac.turn_rate)
            if ac.turn_rate:
                trk = (trk + ac.turn_rate * min(dt, TURN_WINDOW)) % 360
            return lat, lon, trk, False
        if tr <= fx[0][0]:
            f = fx[0]
            return f[1], f[2], f[4], None  # 처음 받은 위치보다 이전 시각 → 그 자리에서 대기 (분석에서 뺌)
        i = len(fx) - 2
        while i > 0 and fx[i][0] > tr:
            i -= 1
        lat, lon, trk = _hermite(fx[i], fx[i + 1], tr, ac.ground)
        return lat, lon, trk, True

    def _place(self, ac: Aircraft, now: float):
        lat, lon, trk, interp = self._truth(ac, now - self.delay)
        ac.t_lat, ac.t_lon, ac.interp = lat, lon, interp
        ac.disp_track = trk if trk is not None else ac.track
        c = ac.corr
        if c:
            along0, cross0, dur, t0, ctrk, xdur = c
            tau = now - t0
            if tau >= max(dur, xdur):
                ac.corr = None
            else:
                a = along0 * (1 - _smooth(min(1.0, max(0.0, tau / dur))))
                x = cross0 * (1 - _smooth(min(1.0, max(0.0, tau / xdur))))
                r = math.radians(ctrk)
                dn = a * math.cos(r) - x * math.sin(r)
                de = a * math.sin(r) + x * math.cos(r)
                coslat = max(0.05, math.cos(math.radians(lat)))
                lat += dn / M_PER_DEG
                lon = ((lon + de / (M_PER_DEG * coslat) + 180) % 360) - 180
        ac.lat, ac.lon = max(-85.0, min(85.0, lat)), lon

    def _set_correction(self, ac: Aircraft, old_lat: float, old_lon: float, now: float):
        """계산 위치가 바뀌었을 때(새 위치, 방식 변경) 화면이 튀지 않게: 지금 화면 위치에서 출발해 차이를 천천히 없앰.
        진행 방향 차이 → 속도를 실제의 ±15% 안에서 조절해 메움 (smoothstep 이라 최고 변화가 15%)
        옆 차이 → 2초 (MLAT 은 4초). 3해리 넘게 벌어지면(데이터 끊겼다 다시 옴 등) 1.5초 동안 미끄러지듯 옮김.
        돌려주는 값: (진행방향 차이 m, 옆 차이 m, 순간이동 거리 m 또는 None), + 는 화면이 앞섰음/오른쪽.
        순간이동일 때는 오차 통계를 흐리지 않게 진행방향/옆 차이를 None 으로."""
        ac.corr = None
        ac.glide_until = 0.0
        self._place(ac, now)
        coslat = max(0.05, math.cos(math.radians(ac.lat)))
        dn = (old_lat - ac.lat) * M_PER_DEG
        de = ((old_lon - ac.lon + 540) % 360 - 180) * M_PER_DEG * coslat
        dist = math.hypot(dn, de)
        trk = ac.disp_track
        v = (ac.gs or 0) * KT
        xdur = MLAT_CROSS_SEC if ac.mlat else CROSS_SEC
        if trk is None or v < 15:
            along, cross = dist, 0.0
            ctrk = math.degrees(math.atan2(de, dn)) % 360 if dist > 0 else 0.0
            dur = xdur
        else:
            r = math.radians(trk)
            along = dn * math.cos(r) + de * math.sin(r)
            cross = -dn * math.sin(r) + de * math.cos(r)
            ctrk = trk
            dmin = MLAT_CORR_MIN_SEC if ac.mlat else CORR_MIN_SEC
            dur = min(CORR_MAX_SEC, max(dmin, 1.5 * abs(along) / (CORR_MAX_DEV * v)))
            dur = max(dur, 1.5 * abs(along) / (CORR_HARD_DEV * v))
        if dist >= JUMP_M:
            if dist < GLIDE_MAX_M:
                ac.corr = (along, cross, GLIDE_SEC, now, ctrk, GLIDE_SEC)
                ac.glide_until = now + GLIDE_SEC
                ac.an_prev = None
                self._place(ac, now)
            else:
                ac.an_prev = None  # 바로 옮김. 속도 측정이 이 점프를 재지 않게
            return None, None, dist
        if dist > 0.5:
            ac.corr = (along, cross, dur, now, ctrk, xdur)
            self._place(ac, now)
        if trk is None or v < 15:
            return None, None, None
        return along, cross, None

    @staticmethod
    def extrapolate_max(ac: Aircraft) -> float:
        """마지막 위치에서 몇 초까지 밀어서 추정할지. 높이 순항 중이면 120초, 아니면 60초."""
        if not ac.ground and ac.alt is not None and ac.alt >= HIGH_ALT_FT:
            return EXTRAPOLATE_MAX_HIGH
        return EXTRAPOLATE_MAX

    def set_motion(self, mode: str, delay: float):
        """움직임 방식 바꾸기. 비교하기 쉽게 바로 새 위치로 옮김 (천천히 따라가면 그동안의 출렁임이 새 방식 통계에 섞임)."""
        delay = max(0.0, float(delay))
        if mode == self.mode and abs(delay - self.delay) < 1e-6:
            return
        now = time.time()
        self.mode, self.delay = mode, delay
        for ac in self.aircraft.values():
            ac.corr = None
            ac.an_prev = None
            if ac.fix_time > 0:
                self._place(ac, now)
        self._stats_cache = (0.0, None)

    def advance(self, now: float | None = None, only=None):
        """데이터를 자주 안 받아도 비행기가 부드럽게 움직이게: 마지막 위치 + 속도 x 지난 시간 (추측 항법).
        Flightradar24 같은 추적 사이트도 업데이트 사이를 이렇게 메움. 너무 오래되면(60초) 멈춤.
        only: 이 hex 들만 (화면에 보이는 것만 자주 계산해서 가볍게)."""
        now = now or time.time()
        if only is None:
            targets = self.aircraft.values()
        else:
            targets = [a for a in (self.aircraft.get(h) for h in only) if a is not None]
        for ac in targets:
            if ac.fix_time > 0:
                self._place(ac, now)
                self._sample_speed(ac, now)

    # ---------- 움직임 분석 ----------
    def _sample_speed(self, ac: Aircraft, now: float):
        """화면에서 실제로 움직인 속도 / 비행기 속도. 1.0 이면 자연스러움, 출렁이면 부자연스러움."""
        if now < ac.glide_until + 0.05:
            ac.an_prev = None  # 미끄러지듯 옮기는 중 → 재지 않음 (순간이동은 따로 셈)
            return
        pv = ac.an_prev
        if pv is None or ac.ground or not ac.gs or ac.gs < 80 or ac.interp is None \
                or now - ac.fix_time > self.extrapolate_max(ac):
            ac.an_prev = (ac.lat, ac.lon, now)
            return
        dt = now - pv[2]
        if dt < 0.2:
            return
        if dt <= 2.0:
            coslat = max(0.05, math.cos(math.radians(ac.lat)))
            dist = math.hypot((ac.lat - pv[0]) * M_PER_DEG, ((ac.lon - pv[1] + 540) % 360 - 180) * M_PER_DEG * coslat)
            self.samples.append((now, ac.hex, dist / dt / (ac.gs * KT), ac.interp, self.mode, self.delay))
        ac.an_prev = (ac.lat, ac.lon, now)

    def motion_stats(self, window: float = 120.0) -> dict:
        """최근 window 초, 지금 방식만. 0.5초마다만 다시 계산 (매 프레임 그리므로)."""
        now = time.time()
        if self._stats_cache[1] is not None and now - self._stats_cache[0] < 0.5:
            return self._stats_cache[1]

        def q(v, p):
            if not v:
                return None
            v = sorted(v)
            return v[min(len(v) - 1, int(len(v) * p))]

        cur = (self.mode, self.delay)
        ev = [e for e in self.events if now - e[0] <= window and (e[3], e[4]) == cur]
        sm = [s for s in self.samples if now - s[0] <= window and (s[4], s[5]) == cur]
        jp = [j for j in self.jumps if now - j[0] <= window and (j[3], j[4]) == cur]
        along = [e[7] for e in ev if e[7] is not None]
        cross = [abs(e[8]) for e in ev if e[8] is not None]
        dev = [abs(s[2] - 1) * 100 for s in sm]
        ratio = [abs(e[10] - 1) * 100 for e in ev if e[10] is not None]
        st = {
            "events": len(ev), "samples": len(sm),
            "age_med": q([e[5] for e in ev], 0.5), "gap_med": q([e[6] for e in ev], 0.5),
            "along_med": q([abs(a) for a in along], 0.5), "along_p90": q([abs(a) for a in along], 0.9),
            "along_bias": q(along, 0.5), "cross_p90": q(cross, 0.9),
            "dev_med": q(dev, 0.5), "dev_p90": q(dev, 0.9), "dev_max": q(dev, 1.0),
            "interp_pct": (100.0 * sum(1 for s in sm if s[3]) / len(sm)) if sm else None,
            "ratio_med": q(ratio, 0.5), "ratio_p90": q(ratio, 0.9),
            "mlat_pct": (100.0 * sum(1 for e in ev if "mlat" in e[11]) / len(ev)) if ev else None,
            "jumps": len(jp), "jump_med_nm": q([j[2] / 1852 for j in jp], 0.5),
            "jump_max_nm": q([j[2] / 1852 for j in jp], 1.0),
        }
        self._stats_cache = (now, st)
        return st

    def export_motion(self, path: str) -> tuple[int, int]:
        """분석 기록을 CSV 두 개로: path (새 위치마다), path 이름_speed.csv (화면 속도 측정)."""
        import csv
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["time", "hex", "flight", "mode", "delay_s", "fix_age_at_arrival_s", "gap_from_prev_fix_s",
                        "along_err_m(+=screen ahead)", "cross_err_m", "gs_kt", "chord_speed_ratio", "pos_type",
                        "source"])
            for e in list(self.events):
                w.writerow([time.strftime("%H:%M:%S", time.localtime(e[0])) + f".{int(e[0] % 1 * 1000):03d}",
                            e[1], e[2], e[3].upper(), f"{e[4]:.1f}", f"{e[5]:.2f}", f"{e[6]:.2f}",
                            "" if e[7] is None else f"{e[7]:.1f}", "" if e[8] is None else f"{e[8]:.1f}",
                            e[9], "" if e[10] is None else f"{e[10]:.3f}", e[11], e[12]])
        base, ext = os.path.splitext(path)
        sp = f"{base}_speed{ext or '.csv'}"
        with open(sp, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["time", "hex", "screen_speed_ratio(1=natural)", "interpolating", "mode", "delay_s"])
            for s in list(self.samples):
                w.writerow([time.strftime("%H:%M:%S", time.localtime(s[0])) + f".{int(s[0] % 1 * 1000):03d}",
                            s[1], f"{s[2]:.3f}", int(bool(s[3])), s[4].upper(), f"{s[5]:.1f}"])
        return len(self.events), len(self.samples)

    def _check_emergency(self, ac: Aircraft):
        txt = ac.emergency_text(raw=True)
        if not txt:
            ac.emer_seen, ac.emer_ok = "", ""
            self._alerted.pop(ac.hex, None)
            return
        if txt != ac.emer_ok:
            now = time.time()
            # 스쿼크든 비상 상태 값이든 두 번째 받을 때 확정 (한 번 튄 값에 '추락' 같은 게 뜨지 않게)
            if ac.emer_seen != txt:
                ac.emer_seen, ac.emer_seen_t = txt, now
                return
            if now - ac.emer_seen_t < 2:  # 같은 데이터 묶음에서 겹쳐 온 것은 한 번으로 침
                return
            ac.emer_ok = txt
        if self._alerted.get(ac.hex) != txt:
            self._alerted[ac.hex] = txt
            self.emergency.emit(ac)

    def clear(self):
        self.aircraft.clear()
        self._alerted.clear()
        self.updated.emit()
