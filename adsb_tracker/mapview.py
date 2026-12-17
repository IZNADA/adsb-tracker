"""지도 위젯. HTML이나 웹엔진 없이 QPainter로 타일과 비행기를 직접 그림."""
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetricsF, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .geo import EARTH_NM, MAX_LAT, TILE, haversine_nm, lonlat_to_world, world_size, world_to_lonlat
from .icons import PLANE
from .store import SNAPSHOT_MAX_AGE, extrapolate
from .theme import theme
from .tiles import TileManager
from .widgets import EmergencyBanner, MapZoomControl, draw_material

MIN_ZOOM, MAX_ZOOM = 2.0, 18.0
# 고도 필터: 키 → (최소 이상, 최대 미만) ft
ALT_FILTERS = {"low": (0, 10000), "mid": (10000, 30000), "high": (30000, 10 ** 6)}
_AIRPORTS = None


def _major_airports() -> list:
    """앱에 같이 넣은 주요 공항 표 (tools/make_airports_major.py, standing-data CC0). 없으면 빈 목록."""
    global _AIRPORTS
    if _AIRPORTS is None:
        import json
        import os
        import sys
        base = getattr(sys, "_MEIPASS", None)
        path = (os.path.join(base, "adsb_tracker", "data", "airports_major.json") if base else
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "airports_major.json"))
        try:
            with open(path, encoding="utf-8") as f:
                _AIRPORTS = json.load(f).get("airports", [])
        except (OSError, ValueError):
            _AIRPORTS = []
    return _AIRPORTS

# 고도(ft) → 색. Apple 시스템 컬러(다크 모드 값: 밝고 선명해서 지도 위에서 잘 보임)
ALT_STOPS = [
    (0, QColor("#FF453A")),      # red
    (2000, QColor("#FF9F0A")),   # orange
    (6000, QColor("#FFD60A")),   # yellow
    (12000, QColor("#32D74B")),  # green
    (20000, QColor("#63E6E2")),  # mint
    (30000, QColor("#0A84FF")),  # blue
    (40000, QColor("#BF5AF2")),  # purple
]
GROUND_COLOR = QColor("#8E8E93")  # gray


def alt_color(alt, ground=False) -> QColor:
    if ground:
        return QColor(GROUND_COLOR)
    if alt is None:
        return QColor(200, 200, 200)
    if alt <= ALT_STOPS[0][0]:
        return QColor(ALT_STOPS[0][1])  # 복사본 (항적에서 투명도를 바꾸므로)
    for (a0, c0), (a1, c1) in zip(ALT_STOPS, ALT_STOPS[1:]):
        if alt <= a1:
            t = (alt - a0) / (a1 - a0)
            return QColor(int(c0.red() + (c1.red() - c0.red()) * t),
                          int(c0.green() + (c1.green() - c0.green()) * t),
                          int(c0.blue() + (c1.blue() - c0.blue()) * t))
    return QColor(ALT_STOPS[-1][1])


class MapView(QWidget):
    aircraftClicked = Signal(object)   # hex 또는 None
    viewChanged = Signal()
    userPanned = Signal()
    homeChanged = Signal(object)       # (lat, lon) 또는 None

    def __init__(self, store, tiles: TileManager, parent=None):
        super().__init__(parent)
        self.store = store
        self.tiles = tiles
        self.zoom = 6.0
        self.center_lat = 36.5
        self.center_lon = 127.8
        self.selected: str | None = None
        self.show_labels = True
        self.show_all_trails = False
        self.show_motion_debug = False  # 보기 → 움직임 분석
        self.military_only = False
        self.filter_text = ""
        self.adv_filter = {}      # {"hide_ground": bool, "alt": ALT_FILTERS 키, "prefixes": [...]}
        self.show_airports = True
        self.route_line = None    # [(lat, lon, 코드)...] 선택 비행기의 위치 확인된 예상 노선
        self.home = None          # (lat, lon) 내 위치. 지도 우클릭으로 정함
        self.home_rings = (50, 100, 200)  # 거리 링 (해리)
        self._press = None
        self._dragging = False
        self._last_center_world = None
        self._screen_pos = {}  # hex -> (x, y) 마지막으로 그린 위치 (클릭 판정용)
        self.live_cover = None  # (lat, lon, 반경해리, 전세계여부) 마지막으로 새 데이터를 받은 범위
        self.snapshot_drawn = 0
        self.paint_ms = 0.0
        self.weather = None  # WeatherLayer (MainWindow 가 넣음)
        self.setMouseTracking(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(400, 300)
        tiles.tileReady.connect(self.update)
        store.updated.connect(self.update)
        self._blink = False
        self._blink_timer = QTimer(self)
        self._blink_timer.timeout.connect(self._on_blink)
        self._blink_timer.start(500)
        theme.changed.connect(self.update)
        # 지도 위에 뜨는 컨트롤
        self.zoom_ctl = MapZoomControl(self)
        self.zoom_ctl.zoomIn.connect(lambda: self.zoom_at(QPointF(self.width() / 2, self.height() / 2), 1))
        self.zoom_ctl.zoomOut.connect(lambda: self.zoom_at(QPointF(self.width() / 2, self.height() / 2), -1))
        self.banner = EmergencyBanner(self)

    def _place_overlays(self):
        w, h = self.width(), self.height()
        self.zoom_ctl.move(w - self.zoom_ctl.width() - 10, h - self.zoom_ctl.height() - 34)
        bw = min(560, w - 40)
        self.banner.setFixedWidth(bw)
        self.banner.adjustSize()
        self.banner.move((w - bw) // 2, 12)

    # ---------- 좌표 변환 ----------
    def _center_world(self):
        return lonlat_to_world(self.center_lon, self.center_lat, self.zoom)

    def screen_to_lonlat(self, px, py):
        cx, cy = self._center_world()
        x = cx + (px - self.width() / 2)
        y = cy + (py - self.height() / 2)
        s = world_size(self.zoom)
        y = max(0.0, min(s, y))
        lon, lat = world_to_lonlat(x, y, self.zoom)
        return ((lon + 180) % 360) - 180, lat

    def lonlat_to_screen(self, lon, lat, cw=None):
        cx, cy = cw or self._center_world()
        x, y = lonlat_to_world(lon, lat, self.zoom)
        W = world_size(self.zoom)
        dx = x - cx
        dx = (dx + W / 2) % W - W / 2  # 가장 가까운 복제본(날짜변경선 처리)
        return self.width() / 2 + dx, self.height() / 2 + (y - cy)

    def _set_center_world(self, x, y):
        s = world_size(self.zoom)
        y = max(0.0, min(s, y))
        lon, lat = world_to_lonlat(x, y, self.zoom)
        self.center_lon = ((lon + 180) % 360) - 180
        self.center_lat = max(-MAX_LAT, min(MAX_LAT, lat))

    def view_info(self) -> dict:
        """데이터 조회용 화면 정보."""
        w, h = self.width(), self.height()
        W = world_size(self.zoom)
        world = w >= W * 0.95
        n = self.screen_to_lonlat(w / 2, 0)[1]
        s = self.screen_to_lonlat(w / 2, h)[1]
        half_deg = (w / 2) / W * 360.0
        west, east = self.center_lon - half_deg, self.center_lon + half_deg
        r = max(haversine_nm(self.center_lat, self.center_lon, n, west),
                haversine_nm(self.center_lat, self.center_lon, s, east),
                haversine_nm(self.center_lat, self.center_lon, n, east),
                haversine_nm(self.center_lat, self.center_lon, s, west))
        if world:
            r = 99999
        return {"center": (self.center_lat, self.center_lon), "bbox": (s, west, n, east),
                "radius_nm": r, "world": world, "military": self.military_only}

    def is_visible(self, ac, margin=20) -> bool:
        x, y = self.lonlat_to_screen(ac.lon, ac.lat)
        return -margin <= x <= self.width() + margin and -margin <= y <= self.height() + margin

    def filter_active(self) -> bool:
        f = self.adv_filter
        return bool(f.get("hide_ground") or f.get("alt") or f.get("prefixes"))

    def passes_filter(self, ac) -> bool:
        """군용만, 검색어, 고급 필터(보기 → 필터)를 모두 만족해야 보임 (AND)."""
        if self.military_only and not ac.military:
            return False
        if self.filter_text:
            t = self.filter_text
            if not (t in ac.flight.upper() or t in ac.reg.upper() or t in ac.hex.upper()
                    or t in ac.type.upper() or t in ac.squawk):
                return False
        f = self.adv_filter
        if f.get("hide_ground") and ac.ground:
            return False
        rng = ALT_FILTERS.get(f.get("alt") or "")
        if rng:
            if ac.ground or ac.alt is None or not (rng[0] <= ac.alt < rng[1]):
                return False
        pre = f.get("prefixes")
        if pre:
            fl, ty = ac.flight.upper(), ac.type.upper()
            if not any(fl.startswith(p) or ty.startswith(p) for p in pre):
                return False
        return True

    def center_on(self, lat, lon, zoom=None):
        if zoom is not None:
            self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        self.center_lat, self.center_lon = lat, lon
        self.update()
        self.viewChanged.emit()

    # ---------- 입력 ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position()
            self._dragging = False
            self._last_center_world = self._center_world()

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        d = e.position() - self._press
        if not self._dragging and (abs(d.x()) + abs(d.y())) > 4:
            self._dragging = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.userPanned.emit()
        if self._dragging:
            cx, cy = self._last_center_world
            self._set_center_world(cx - d.x(), cy - d.y())
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        if self._dragging:
            self.unsetCursor()
            self.viewChanged.emit()
        else:
            self.aircraftClicked.emit(self._hit_test(e.position()))
        self._press = None
        self._dragging = False

    def contextMenuEvent(self, e):
        from PySide6.QtWidgets import QMenu
        lon, lat = self.screen_to_lonlat(e.pos().x(), e.pos().y())
        m = QMenu(self)
        a_set = m.addAction("여기를 내 위치로 (거리 링)")
        a_clear = m.addAction("내 위치 지우기")
        a_clear.setEnabled(self.home is not None)
        a = m.exec(e.globalPos())
        if a is a_set:
            self.set_home((lat, lon))
        elif a is a_clear:
            self.set_home(None)

    def set_home(self, home, emit=True):
        self.home = tuple(home) if home else None
        self.update()
        if emit:
            self.homeChanged.emit(self.home)

    def _draw_home(self, p: QPainter):
        """내 위치 점 + 50/100/200해리 거리 링 (대원 거리라 위도가 높으면 찌그러져 보임)."""
        if not self.home:
            return
        lat0, lon0 = self.home
        cw = self._center_world()
        col = QColor(theme.c("accent"))
        col.setAlpha(150)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(theme.font("caption1", zone="map"))
        p0, l0 = math.radians(lat0), math.radians(lon0)
        for r in self.home_rings:
            d = r / EARTH_NM
            pts = []
            for i in range(0, 361, 5):
                b = math.radians(i)
                p2 = math.asin(math.sin(p0) * math.cos(d) + math.cos(p0) * math.sin(d) * math.cos(b))
                l2 = l0 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p0), math.cos(d) - math.sin(p0) * math.sin(p2))
                pts.append(QPointF(*self.lonlat_to_screen(math.degrees(l2), math.degrees(p2), cw)))
            pen = QPen(col, 1.2, Qt.PenStyle.DashLine)
            p.setPen(pen)
            for a, b in zip(pts, pts[1:]):
                if abs(a.x() - b.x()) < self.width() / 2:  # 날짜변경선에서 가로선 안 그림
                    p.drawLine(a, b)
            p.drawText(pts[0] + QPointF(4, -4), f"{r}nm")
        x, y = self.lonlat_to_screen(lon0, lat0, cw)
        p.setPen(QPen(QColor("white"), 2))
        p.setBrush(theme.c("accent"))
        p.drawEllipse(QPointF(x, y), 5, 5)

    def _draw_airports(self, p: QPainter):
        """공항 레이어 (보기 → 공항 표시). 노선 수가 많은 공항부터, 확대할수록 더 많이 (겹침 방지)."""
        if not self.show_airports:
            return
        aps = _major_airports()
        if not aps:
            return
        n = 40 if self.zoom < 4.5 else 150 if self.zoom < 5.5 else 450 if self.zoom < 6.5 else len(aps)
        cw = self._center_world()
        w, h = self.width(), self.height()
        col = QColor(theme.c("label2"))
        col.setAlpha(215)
        p.setFont(theme.font("caption2", zone="map"))
        fm = QFontMetricsF(p.font())
        taken = []  # 이름표 겹침 방지
        label = self.zoom >= 5.5
        for icao, iata, lat, lon, _k in aps[:n]:
            x, y = self.lonlat_to_screen(lon, lat, cw)
            if not (-10 <= x <= w + 10 and -10 <= y <= h + 10):
                continue
            p.setPen(QPen(col, 1.3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(x - 3, y - 3, 6, 6))
            if label:
                t = iata or icao
                r = QRectF(x + 5, y - fm.height() / 2, fm.horizontalAdvance(t) + 2, fm.height())
                if not any(r.intersects(o) for o in taken):
                    taken.append(r)
                    p.setPen(col)
                    p.drawText(r, Qt.AlignmentFlag.AlignVCenter, t)

    def set_route_line(self, pts):
        self.route_line = pts
        self.update()

    def _draw_route(self, p: QPainter):
        """선택한 비행기의 예상 노선: 공항 사이 대원 경로 점선 (흐리게, 지도 정보를 가리지 않게)."""
        pts = self.route_line
        if not pts or not self.selected or len(pts) < 2:
            return
        cw = self._center_world()
        col = QColor(theme.c("label"))
        col.setAlpha(110)
        p.setPen(QPen(col, 1.6, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for (la1, lo1, _), (la2, lo2, _) in zip(pts, pts[1:]):
            # 대원 경로를 64조각으로 (구면 선형 보간)
            a1, b1, a2, b2 = map(math.radians, (la1, lo1, la2, lo2))
            v1 = (math.cos(a1) * math.cos(b1), math.cos(a1) * math.sin(b1), math.sin(a1))
            v2 = (math.cos(a2) * math.cos(b2), math.cos(a2) * math.sin(b2), math.sin(a2))
            om = math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(v1, v2)))))
            prev = None
            for i in range(65):
                t = i / 64
                if om < 1e-9:
                    v = v1
                else:
                    s1, s2 = math.sin((1 - t) * om) / math.sin(om), math.sin(t * om) / math.sin(om)
                    v = tuple(s1 * x + s2 * y for x, y in zip(v1, v2))
                lat = math.degrees(math.atan2(v[2], math.hypot(v[0], v[1])))
                lon = math.degrees(math.atan2(v[1], v[0]))
                q = QPointF(*self.lonlat_to_screen(lon, lat, cw))
                if prev is not None and abs(prev.x() - q.x()) < self.width() / 2:
                    p.drawLine(prev, q)
                prev = q
        p.setFont(theme.font("caption1", 600, zone="map"))
        for lat, lon, code in pts:
            x, y = self.lonlat_to_screen(lon, lat, cw)
            p.setPen(QPen(QColor("white"), 1.5))
            p.setBrush(col)
            p.drawEllipse(QPointF(x, y), 4, 4)
            if code:
                p.setPen(theme.c("label"))
                p.drawText(QPointF(x + 7, y - 6), code)

    def _hit_test(self, p):
        best, best_d = None, 14 ** 2
        for h, (x, y) in self._screen_pos.items():
            d = (x - p.x()) ** 2 + (y - p.y()) ** 2
            if d < best_d:
                best, best_d = h, d
        return best

    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120.0
        if steps == 0:
            return
        self.zoom_at(e.position(), steps * 0.5)

    def zoom_at(self, pos, dz):
        new_zoom = max(MIN_ZOOM, min(MAX_ZOOM, self.zoom + dz))
        if new_zoom == self.zoom:
            return
        lon, lat = self.screen_to_lonlat(pos.x(), pos.y())
        self.zoom = new_zoom
        x, y = lonlat_to_world(lon, lat, self.zoom)
        self._set_center_world(x - (pos.x() - self.width() / 2), y - (pos.y() - self.height() / 2))
        self.update()
        self.viewChanged.emit()

    def keyPressEvent(self, e):
        c = QPointF(self.width() / 2, self.height() / 2)
        k = e.key()
        if k in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_at(c, 1)
        elif k == Qt.Key.Key_Minus:
            self.zoom_at(c, -1)
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_overlays()
        self.viewChanged.emit()

    def _on_blink(self):
        self._blink = not self._blink
        if any(a.emergency_text() for a in self.store.aircraft.values()):
            self.update()

    # ---------- 그리기 ----------
    def paintEvent(self, e):
        t0 = time.perf_counter()
        p = QPainter(self)
        p.fillRect(self.rect(), theme.c("map_bg"))
        self._draw_tiles(p)
        if self.weather is not None and self.weather.enabled:
            self._draw_weather(p)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._draw_airports(p)
        self._draw_home(p)
        self._draw_route(p)
        self._draw_aircraft(p)
        self._draw_overlay(p)
        if self.show_motion_debug:
            self._draw_motion_panel(p)
        p.end()
        # 그리는 데 걸린 시간 (움직임을 얼마나 자주 그릴지 정할 때 씀). 튀는 값은 부드럽게
        ms = (time.perf_counter() - t0) * 1000
        self.paint_ms = ms if ms > self.paint_ms else self.paint_ms * 0.8 + ms * 0.2

    def _draw_tiles(self, p: QPainter):
        z = int(max(0, min(19, round(self.zoom))))
        scale = 2.0 ** (self.zoom - z)
        ts = TILE * scale
        cx, cy = lonlat_to_world(self.center_lon, self.center_lat, z)
        w, h = self.width(), self.height()
        n = 2 ** z
        left = cx - w / 2 / scale
        top = cy - h / 2 / scale
        x0, x1 = math.floor(left / TILE), math.floor((left + w / scale) / TILE)
        y0, y1 = max(0, math.floor(top / TILE)), min(n - 1, math.floor((top + h / scale) / TILE))
        missing = []
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, abs(scale - 1) > 0.01)
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                wx = tx % n
                sx = (tx * TILE - left) * scale
                sy = (ty * TILE - top) * scale
                target = QRectF(sx, sy, ts + 0.5, ts + 0.5)
                pix = self.tiles.get(z, wx, ty)
                if pix is not None:
                    p.drawPixmap(target, pix, QRectF(0, 0, pix.width(), pix.height()))
                    continue
                missing.append((z, wx, ty))
                # 아직 없으면 메모리에 있는 상위 타일을 확대해서 임시로 보여줌
                for up in range(1, 6):
                    pz = z - up
                    if pz < 0:
                        break
                    ppix = self.tiles.get(pz, wx >> up, ty >> up, allow_disk=False)
                    if ppix is not None:
                        sub = TILE / (2 ** up)
                        ox = (wx - ((wx >> up) << up)) * sub
                        oy = (ty - ((ty >> up) << up)) * sub
                        k = ppix.width() / TILE
                        p.drawPixmap(target, ppix, QRectF(ox * k, oy * k, sub * k, sub * k))
                        break
        if missing:
            # 화면 가운데 타일부터 받기
            mx, my = cx / TILE, cy / TILE
            missing.sort(key=lambda t: (t[1] - mx) ** 2 + (t[2] - my) ** 2)
            self.tiles.want(missing)

    def _draw_weather(self, p: QPainter):
        """날씨 레이더를 반투명하게. 레이더 타일은 확대 7까지라 더 확대하면 7 타일을 늘림."""
        from .weather import MAX_Z
        wl = self.weather
        z = int(max(0, min(MAX_Z, round(self.zoom))))
        scale = 2.0 ** (self.zoom - z)
        ts = TILE * scale
        cx, cy = lonlat_to_world(self.center_lon, self.center_lat, z)
        w, h = self.width(), self.height()
        n = 2 ** z
        left = cx - w / 2 / scale
        top = cy - h / 2 / scale
        x0, x1 = math.floor(left / TILE), math.floor((left + w / scale) / TILE)
        y0, y1 = max(0, math.floor(top / TILE)), min(n - 1, math.floor((top + h / scale) / TILE))
        missing = []
        p.save()
        p.setOpacity(0.6)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                wx = tx % n
                pix = wl.get(z, wx, ty)
                if pix is None:
                    if (z, wx, ty) not in missing:
                        missing.append((z, wx, ty))
                    continue
                sx = (tx * TILE - left) * scale
                sy = (ty * TILE - top) * scale
                p.drawPixmap(QRectF(sx, sy, ts + 0.5, ts + 0.5), pix, QRectF(0, 0, pix.width(), pix.height()))
        p.restore()
        if missing:
            mx, my = cx / TILE, cy / TILE
            missing.sort(key=lambda t: (t[1] - mx) ** 2 + (t[2] - my) ** 2)
            wl.want(missing)

    def _draw_aircraft(self, p: QPainter):
        cw = self._center_world()
        w, h = self.width(), self.height()
        self._screen_pos = {}
        small = self.zoom < 5
        size = 0.75 if small else (1.0 if self.zoom < 8 else 1.15)
        labels = self.show_labels and self.zoom >= 7
        p.setFont(theme.font("caption2", 600, zone="map"))
        outline = QPen(theme.c("plane_outline"), 1.0)
        outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

        self._draw_snapshot(p, cw, size)

        visible = []
        for ac in self.store.aircraft.values():
            if not self.passes_filter(ac):
                continue
            x, y = self.lonlat_to_screen(ac.lon, ac.lat, cw)
            if -30 <= x <= w + 30 and -30 <= y <= h + 30:
                visible.append((ac, x, y))

        # 항적
        if self.show_all_trails and not small:
            for ac, _, _ in visible:
                self._draw_trail(p, ac, cw, width=1.2, alpha=140)
        sel = self.store.aircraft.get(self.selected) if self.selected else None
        if sel and self.passes_filter(sel):
            self._draw_trail(p, sel, cw, width=2.5, alpha=255)
            if self.show_motion_debug:
                self._draw_motion_marks(p, sel, cw)

        # 낮은 고도가 아래, 높은 고도가 위에 그려지게
        visible.sort(key=lambda t: (t[0].alt or 0))
        for ac, x, y in visible:
            self._screen_pos[ac.hex] = (x, y)
            col = alt_color(ac.alt, ac.ground)
            if ac.hex == self.selected:
                # 선택: 강조색 후광 (Apple Maps 선택 핀 느낌)
                halo = theme.c("accent")
                halo.setAlphaF(0.22)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QPointF(x, y), 17, 17)
                p.setPen(QPen(theme.c("accent"), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(x, y), 17, 17)
            p.save()
            p.translate(x, y)
            trk = ac.disp_track if ac.disp_track is not None else ac.track
            if trk is not None:
                p.rotate(trk)
            p.scale(size, size)
            p.setPen(outline)
            p.setBrush(QBrush(col))
            p.drawPath(PLANE)
            p.restore()
            emer = ac.emergency_text()
            if emer:
                red = theme.c("red")
                p.setPen(QPen(red, 2.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(x, y), 15, 15)
                if self._blink:  # 퍼지는 고리
                    red.setAlphaF(0.45)
                    p.setPen(QPen(red, 2))
                    p.drawEllipse(QPointF(x, y), 22, 22)
            elif ac.military and (self.zoom >= 5 or self.military_only):
                p.setPen(QPen(theme.c("orange"), 1.4, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(x, y), 13, 13)
            if labels or ac.hex == self.selected or emer:
                self._draw_label(p, ac, x, y, emer)

    def _draw_snapshot(self, p, cw, size):
        """앱 켤 때 받아 둔 전 세계 미리보기 중, 아직 새 데이터를 안 받은 곳의 비행기만 흐리게.
        클릭은 안 됨. 그 지역을 새로 받으면 진짜 데이터로 바뀜."""
        self.snapshot_drawn = 0
        snap = self.store.snapshot
        if not snap or self.military_only or self.filter_text or self.filter_active():
            return
        now = time.time()
        if now - self.store.snapshot_time > SNAPSHOT_MAX_AGE:
            return
        cov = self.live_cover
        if cov and cov[3]:
            return  # 지금 전 세계를 새로 받고 있음 → 미리보기 필요 없음
        w, h = self.width(), self.height()
        s, west, n, east = self.view_info()["bbox"]
        m = 2.5  # 10분 동안 움직일 수 있는 거리만큼 여유
        wide = east - west >= 359
        live = self.store.aircraft
        pts = []
        for hx, lat, lon, alt, gs, trk, t, _ in snap:
            if lat < s - m or lat > n + m:
                continue
            if not wide and not (west - m * 2 <= lon <= east + m * 2 or west - m * 2 <= lon + 360 <= east + m * 2
                                 or west - m * 2 <= lon - 360 <= east + m * 2):
                continue
            if hx in live:
                continue
            if gs and trk is not None:
                lat, lon = extrapolate(lat, lon, gs, trk, min(now - t, SNAPSHOT_MAX_AGE))
            if cov and haversine_nm(cov[0], cov[1], lat, lon) <= cov[2]:
                continue  # 새 데이터를 받은 범위 안 → 거기엔 진짜 데이터만
            x, y = self.lonlat_to_screen(lon, lat, cw)
            if -30 <= x <= w + 30 and -30 <= y <= h + 30:
                pts.append((x, y, alt, trk))
        if not pts:
            return
        p.save()
        p.setOpacity(0.38)
        p.setPen(Qt.PenStyle.NoPen)
        sz = size * 0.85
        for x, y, alt, trk in pts:
            p.save()
            p.translate(x, y)
            if trk is not None:
                p.rotate(trk)
            p.scale(sz, sz)
            p.setBrush(alt_color(alt))
            p.drawPath(PLANE)
            p.restore()
        p.restore()
        self.snapshot_drawn = len(pts)

    def _draw_label(self, p, ac, x, y, emer):
        txt = ac.label
        if self.zoom >= 9 and ac.alt is not None:
            txt += f"  {'지상' if ac.ground else f'{ac.alt // 100:03d}'}"
        if emer:
            txt += f"  {emer}"
        fm = p.fontMetrics()
        hgt = fm.height() + 4
        r = QRectF(x + 13, y - hgt / 2, fm.horizontalAdvance(txt) + 14, hgt)
        # 캡슐 모양 이름표 (지도 위 재질)
        if emer:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.c("red"))
        else:
            p.setPen(QPen(theme.c("material_border"), 1))
            p.setBrush(theme.c("material"))
        p.drawRoundedRect(r, hgt / 2, hgt / 2)
        p.setPen(QColor(255, 255, 255) if emer else theme.c("material_label"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, txt)

    def _draw_trail(self, p, ac, cw, width, alpha):
        if len(ac.trail) < 1:
            return
        pts = self._trail_points(ac)
        if len(pts) < 2:
            return
        prev = None
        for lat, lon, alt, _ in pts:
            sx, sy = self.lonlat_to_screen(lon, lat, cw)
            if prev is not None and abs(sx - prev[0]) < self.width():  # 날짜변경선 넘는 선은 생략
                c = alt_color(alt)
                c.setAlpha(alpha)
                p.setPen(QPen(c, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(*prev), QPointF(sx, sy))
            prev = (sx, sy)

    def _trail_points(self, ac) -> list:
        """항적 = 받은 위치 중 화면 시각(지금 - 지연) 이전 것 + 지금 아이콘 위치.
        아이콘보다 앞에 있는 위치는 뺌 (선이 비행기를 앞질렀다가 되돌아오는 것처럼 보이지 않게)."""
        tr = time.time() - self.store.delay
        pts = [q for q in ac.trail if q[3] <= tr + 0.05]
        trk = ac.disp_track if ac.disp_track is not None else ac.track
        if trk is not None and not ac.ground:
            r = math.radians(trk)
            sn, se = math.cos(r), math.sin(r)
            coslat = max(0.05, math.cos(math.radians(ac.lat)))
            while pts:
                la, lo = pts[-1][0], pts[-1][1]
                dn = (la - ac.lat) * 111120.0
                de = ((lo - ac.lon + 540) % 360 - 180) * 111120.0 * coslat
                if dn * sn + de * se > 0:  # 진행 방향으로 아이콘보다 앞
                    pts.pop()
                else:
                    break
        pts.append((ac.lat, ac.lon, ac.alt, 0))
        return pts

    def _draw_motion_marks(self, p: QPainter, ac, cw):
        """움직임 분석: 선택한 비행기의 받은 위치(점), 보정 전 계산 위치(빈 원), 둘 사이 선."""
        p.save()
        dot = QColor(255, 59, 48)
        p.setPen(QPen(QColor(255, 255, 255, 220), 1.0))
        p.setBrush(dot)
        for f in ac.fixes:
            x, y = self.lonlat_to_screen(f[2], f[1], cw)
            p.drawEllipse(QPointF(x, y), 3.5, 3.5)
        ix, iy = self.lonlat_to_screen(ac.lon, ac.lat, cw)
        tx, ty = self.lonlat_to_screen(ac.t_lon, ac.t_lat, cw)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 122, 255), 2.0))
        p.drawEllipse(QPointF(tx, ty), 7, 7)
        if math.hypot(tx - ix, ty - iy) > 1:
            p.setPen(QPen(QColor(0, 122, 255), 1.2, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(ix, iy), QPointF(tx, ty))
        p.restore()

    def _draw_motion_panel(self, p: QPainter):
        """움직임 분석 카드 (왼쪽 위). 최근 2분, 지금 방식 기준."""
        st = self.store.motion_stats()
        from .store import MOTION_MODES

        def f(v, fmt="{:.0f}", unit=""):
            return "–" if v is None else fmt.format(v) + unit

        rows = [
            ("방식", f"{MOTION_MODES.get(self.store.mode, self.store.mode)}  (지연 {self.store.delay:.1f}초)"),
            ("새 위치 / 측정", f"{st['events']}개 / {st['samples']}개  (최근 2분)"),
            ("위치 도착까지", f"중간 {f(st['age_med'], '{:.1f}', '초')}  · 위치 간격 {f(st['gap_med'], '{:.1f}', '초')}"),
            ("진행방향 오차", f"중간 {f(st['along_med'], unit='m')}  90% {f(st['along_p90'], unit='m')}  "
                         f"치우침 {f(st['along_bias'], '{:+.0f}', 'm')}"),
            ("옆 오차 90%", f(st['cross_p90'], unit="m")),
            ("화면 속도 출렁임", f"중간 {f(st['dev_med'], unit='%')}  90% {f(st['dev_p90'], unit='%')}  "
                           f"최대 {f(st['dev_max'], unit='%')}"),
            ("받은 위치 사이 잇는 비율", f(st['interp_pct'], unit="%")),
            ("위치 간격 속도 불일치", f"중간 {f(st['ratio_med'], unit='%')}  90% {f(st['ratio_p90'], unit='%')}"),
            ("MLAT 비율", f(st['mlat_pct'], unit="%")),
            ("순간이동 (3해리 넘게)", f"{st['jumps']}번" + (f"  중간 {f(st['jump_med_nm'], '{:.1f}', '해리')}  "
                                                       f"최대 {f(st['jump_max_nm'], '{:.1f}', '해리')}"
                                                       if st['jumps'] else "") + "  · 출렁임에서 뺌"),
        ]
        sel = self.store.aircraft.get(self.selected) if self.selected else None
        if sel:
            rows.append(("선택 비행기", f"{sel.label}  {'첫 위치 대기' if sel.interp is None else ('잇는 중' if sel.interp else '추정 중')}  "
                                   f"마지막 위치 {time.time() - sel.fix_time:.1f}초 전"))
        f_t = theme.font("caption1", 600, zone="map")
        f_v = theme.font("caption1", tabular=True, zone="map")
        fm_t, fm_v = QFontMetricsF(f_t), QFontMetricsF(f_v)
        lw = max(fm_t.horizontalAdvance(k) for k, _ in rows) + 14
        vw = max(fm_v.horizontalAdvance(v) for _, v in rows)
        lh = max(fm_t.height(), fm_v.height()) + 3
        top = 12 + fm_v.height() + 8 + 10
        card = QRectF(12, top, lw + vw + 28, lh * len(rows) + 20)
        draw_material(p, card, 10)
        lab, lab2 = theme.c("material_label"), theme.c("material_label")
        lab2.setAlphaF(lab2.alphaF() * 0.7)
        y = card.top() + 10
        for k, v in rows:
            p.setFont(f_t)
            p.setPen(lab2)
            p.drawText(QRectF(card.left() + 14, y, lw, lh), Qt.AlignmentFlag.AlignVCenter, k)
            p.setFont(f_v)
            p.setPen(lab)
            p.drawText(QRectF(card.left() + 14 + lw, y, vw + 4, lh), Qt.AlignmentFlag.AlignVCenter, v)
            y += lh

    def _draw_overlay(self, p: QPainter):
        w, h = self.width(), self.height()
        lab, lab2 = theme.c("material_label"), theme.c("material_label")
        lab2.setAlphaF(lab2.alphaF() * 0.65)
        f_cap = theme.font("caption2", 600, zone="map")
        f_small = theme.font("caption1", tabular=True, zone="map")
        fmc = QFontMetricsF(f_cap)

        # 고도 범례: 왼쪽 아래 반투명 카드
        cw_, ch_ = 236, 30 + fmc.height() * 2
        card = QRectF(12, h - ch_ - 12, cw_, ch_)
        draw_material(p, card, 10)
        gx, gw = card.left() + 12, cw_ - 24
        gy = card.top() + 10 + fmc.height() + 4
        p.setFont(f_cap)
        p.setPen(lab)
        p.drawText(QPointF(gx, card.top() + 8 + fmc.ascent()), "고도")
        p.setPen(lab2)
        p.drawText(QRectF(gx, card.top() + 8, gw, fmc.height()),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "피트")
        grad = QLinearGradient(gx, 0, gx + gw, 0)
        for a, c in ALT_STOPS:
            grad.setColorAt(a / ALT_STOPS[-1][0], c)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(QRectF(gx, gy, gw, 6), 3, 3)
        p.setFont(f_small)
        p.setPen(lab2)
        for a in (0, 10000, 20000, 30000, 40000):
            x = gx + gw * a / ALT_STOPS[-1][0]
            al = Qt.AlignmentFlag.AlignLeft if a == 0 else (
                Qt.AlignmentFlag.AlignRight if a == 40000 else Qt.AlignmentFlag.AlignHCenter)
            rx = x if a == 0 else (x - 40 if a == 40000 else x - 20)
            p.drawText(QRectF(rx, gy + 8, 40, fmc.height()), al | Qt.AlignmentFlag.AlignTop,
                       "0" if a == 0 else f"{a // 1000}k")

        # 저작권 표시: 오른쪽 아래 작은 캡슐
        att = self.tiles.attribution
        if self.weather is not None and self.weather.enabled:
            att += "  ·  " + self.weather.attribution()
        fms = QFontMetricsF(f_small)
        aw, ah = fms.horizontalAdvance(att) + 14, fms.height() + 4
        r = QRectF(w - aw - 10, h - ah - 8, aw, ah)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c("material"))
        p.drawRoundedRect(r, ah / 2, ah / 2)
        p.setPen(lab2)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, att)

        # 확대 단계와 중심 좌표: 왼쪽 위 캡슐
        txt = f"줌 {self.zoom:.1f}   {self.center_lat:.3f}, {self.center_lon:.3f}"
        tw, th = fms.horizontalAdvance(txt) + 18, fms.height() + 8
        r = QRectF(12, 12, tw, th)
        draw_material(p, r, th / 2)
        p.setPen(lab)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, txt)
