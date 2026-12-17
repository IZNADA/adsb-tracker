"""기록 재생: 저장한 위치 기록(SQLite positions)을 시간 막대로 다시 보기.

실시간 store 대신 ReplayStore 를 지도와 목록에 끼워서 보여 줌. 그동안 데이터 받기는 멈춤.
각 비행기는 기록된 두 위치 사이를 직선으로 잇고, 마지막 기록 뒤 GAP_MAX 초가 지나면 사라짐."""
import bisect
import sqlite3
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QPushButton, QSlider, QWidget

from .store import Aircraft, AircraftStore, extrapolate
from .widgets import label

GAP_MAX = 60.0       # 기록이 이만큼 끊기면 그 사이는 잇지 않음 (비행기를 숨김)
TRAIL_SEC = 15 * 60  # 항적은 최근 15분만
SPEEDS = (1, 5, 20, 60, 300)


class ReplayStore(AircraftStore):
    """기록에서 읽은 장면. set_time(t) 으로 그 시각의 비행기들을 만듦."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tracks: dict[str, tuple[list, list]] = {}  # hex → (시각 목록, (시각, 위도, 경도, 고도, 속도, 방향, 스쿼크, 편명))
        self.meta: dict[str, tuple] = {}                # hex → (등록, 기종, 군용)
        self.t0 = self.t1 = 0.0
        self.t = 0.0
        self.delay = 0.0
        self._last_emit = 0.0

    def load(self, path: str, t0: float | None = None, t1: float | None = None) -> int:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            q = "SELECT ts, hex, flight, lat, lon, alt, gs, track, squawk FROM positions"
            args = ()
            if t0 is not None and t1 is not None:
                q += " WHERE ts BETWEEN ? AND ?"
                args = (t0, t1)
            rows = db.execute(q + " ORDER BY hex, ts", args).fetchall()
            for h, reg, typ, mil in db.execute(
                    "SELECT hex, reg, type, MAX(military) FROM sightings GROUP BY hex"):
                self.meta[h] = (reg or "", typ or "", bool(mil))
        finally:
            db.close()
        tracks: dict[str, tuple[list, list]] = {}
        for ts, h, fl, lat, lon, alt, gs, trk, sq in rows:
            if lat is None or lon is None:
                continue
            ts_l, pts = tracks.setdefault(h, ([], []))
            if ts_l and ts - ts_l[-1] < 0.5:
                continue
            ts_l.append(ts)
            pts.append((ts, lat, lon, alt, gs, trk, sq or "", fl or ""))
        self.tracks = tracks
        if rows:
            self.t0 = min(v[0][0] for v in tracks.values())
            self.t1 = max(v[0][-1] for v in tracks.values())
        self.t = self.t0
        return len(rows)

    @staticmethod
    def sessions(path: str, gap: float = 300.0) -> list[tuple[float, float, int]]:
        """기록 구간 목록 (시작, 끝, 위치 수). 5분 넘게 비면 다른 구간."""
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            ts = [r[0] for r in db.execute("SELECT ts FROM positions ORDER BY ts")]
        finally:
            db.close()
        out = []
        for t in ts:
            if out and t - out[-1][1] <= gap:
                out[-1][1] = t
                out[-1][2] += 1
            else:
                out.append([t, t, 1])
        return [tuple(s) for s in out]

    def set_time(self, t: float, force: bool = False):
        self.t = t
        live: dict[str, Aircraft] = {}
        for h, (ts_l, pts) in self.tracks.items():
            i = bisect.bisect_right(ts_l, t) - 1
            if i < 0:
                continue
            a = pts[i]
            if t - a[0] > GAP_MAX:
                continue
            ac = self.aircraft.get(h) or Aircraft(hex=h, first_seen=pts[0][0])
            reg, typ, mil = self.meta.get(h, ("", "", False))
            ac.reg, ac.type, ac.military = reg, typ, mil
            ac.flight, ac.squawk = a[7], a[6]
            ac.alt, ac.gs, ac.track = a[3], a[4], a[5]
            ac.ground = a[3] == 0
            b = pts[i + 1] if i + 1 < len(pts) else None
            if b and b[0] - a[0] <= GAP_MAX:
                k = (t - a[0]) / max(1e-3, b[0] - a[0])
                dlon = (b[2] - a[2] + 540) % 360 - 180
                lat, lon = a[1] + (b[1] - a[1]) * k, a[2] + dlon * k
                lon = (lon + 180) % 360 - 180
            elif a[4] and a[5] is not None and not ac.ground:
                lat, lon = extrapolate(a[1], a[2], a[4], a[5], t - a[0])
            else:
                lat, lon = a[1], a[2]
            ac.lat = ac.t_lat = ac.fix_lat = lat
            ac.lon = ac.t_lon = ac.fix_lon = lon
            ac.disp_track = ac.track
            ac.fix_time = ac.last_seen = a[0]
            ac.interp = True
            # 실시간과 같은 규칙: 바로 앞 기록도 같은 스쿼크여야 비상으로 침 (한 번 튄 값 무시)
            prev_pt = pts[i - 1] if i > 0 else None
            ac.emer_ok = (ac.emergency_text(raw=True) or "") if prev_pt and prev_pt[6] == a[6] else ""
            ac.source = "기록"
            j0 = bisect.bisect_left(ts_l, t - TRAIL_SEC)
            ac.trail.clear()
            prev = None
            for p in pts[j0:i + 1]:
                if prev is not None and p[0] - prev[0] > GAP_MAX:
                    ac.trail.clear()  # 끊긴 앞부분은 버림
                ac.trail.append((p[1], p[2], p[3], 0.0))
                prev = p
            live[h] = ac
        self.aircraft = live
        # 목록, 상세 정보 갱신은 0.5초에 한 번이면 충분 (재생은 초당 10번 움직임)
        m = time.monotonic()
        if force or m - self._last_emit >= 0.5:
            self._last_emit = m
            self.updated.emit()

    # 실시간 전용 동작은 막음
    def ingest(self, items, source):
        return []

    def advance(self, now=None, only=None):
        pass


class ReplayBar(QFrame):
    """지도 아래 재생 막대: ▶/⏸, 속도, 시간 막대, 시각, 닫기."""
    closeRequested = Signal()
    timeChanged = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ReplayBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(10)
        self.play = QPushButton("▶")
        self.play.setFixedWidth(40)
        self.play.setToolTip("재생 / 멈춤")
        self.play.clicked.connect(self.toggle)
        self.speed = QComboBox()
        for s in SPEEDS:
            self.speed.addItem(f"{s}배", s)
        self.speed.setCurrentIndex(2)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setMinimumWidth(220)
        self.slider.valueChanged.connect(self._on_slider)
        self.time_lb = label("", tone="secondary")
        self.time_lb.setMinimumWidth(150)
        self.count_lb = label("", tone="secondary")
        self.close_btn = QPushButton("실시간으로 돌아가기")
        self.close_btn.clicked.connect(self.closeRequested)
        lay.addWidget(label("기록 재생", weight="semibold"))
        lay.addWidget(self.play)
        lay.addWidget(self.speed)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.time_lb)
        lay.addWidget(self.count_lb)
        lay.addWidget(self.close_btn)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._step)
        self._t0 = self._t1 = 0.0
        self._t = 0.0
        self._last = 0.0
        self._quiet = False

    def set_range(self, t0: float, t1: float):
        self._t0, self._t1 = t0, max(t1, t0 + 1)
        self._quiet = True
        self.slider.setRange(0, int(self._t1 - self._t0))
        self.slider.setValue(0)
        self._quiet = False
        self.seek(t0)

    def seek(self, t: float):
        self._t = min(self._t1, max(self._t0, t))
        self._quiet = True
        self.slider.setValue(int(self._t - self._t0))
        self._quiet = False
        span = self._t1 - self._t0
        fmt = "%m-%d %H:%M:%S" if span >= 86400 else "%H:%M:%S"
        self.time_lb.setText(f"{time.strftime(fmt, time.localtime(self._t))}  / "
                             f"{time.strftime('%H:%M', time.localtime(self._t1))}")
        self.timeChanged.emit(self._t)

    def _on_slider(self, v):
        if not self._quiet:
            self.seek(self._t0 + v)

    def toggle(self):
        if self.timer.isActive():
            self.timer.stop()
            self.play.setText("▶")
        else:
            if self._t >= self._t1:
                self.seek(self._t0)
            self._last = time.monotonic()
            self.timer.start()
            self.play.setText("⏸")

    def stop(self):
        self.timer.stop()
        self.play.setText("▶")

    def _step(self):
        now = time.monotonic()
        dt, self._last = now - self._last, now
        self.seek(self._t + dt * float(self.speed.currentData()))
        if self._t >= self._t1:
            self.stop()

    def set_count(self, n: int):
        self.count_lb.setText(f"{n:,}대")


def describe_session(s) -> str:
    t0, t1, n = s
    return (f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(t0))} ~ {time.strftime('%H:%M', time.localtime(t1))}"
            f"  ({max(1, round((t1 - t0) / 60))}분, 위치 {n:,}개)")
