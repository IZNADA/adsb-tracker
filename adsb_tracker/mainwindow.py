import json
import math
import os
import time

from PySide6.QtCore import QEvent, QItemSelectionModel, QPointF, QRectF, QSettings, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QIcon, QKeySequence, QLinearGradient, QPainter,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
                               QLineEdit,
                               QListView, QMainWindow, QMenu, QMessageBox, QSizePolicy, QSplitter, QSystemTrayIcon,
                               QToolBar, QToolButton, QVBoxLayout, QWidget)

from .details import DetailPanel, Lookup
from .standing import StandingData
from .fonts import DEFAULT_FAMILY, apply_font
from .icons import PLANE
from .mapview import MapView
from .net import Net
from .recorder import Recorder
from .replay import ReplayBar, ReplayStore, describe_session
from .weather import WeatherLayer
from .settings_dialog import SettingsDialog
from .geo import haversine_nm
from .sources import MAX_RADIUS_NM, Fetcher, parse_readsb
from .store import B_EXTRA_DELAY, MOTION_MODES, SNAPSHOT_MAX_AGE, TRAIL_MAX, AircraftStore
from . import history
from . import table as table_mod
from . import watch
from .table import SORTS, AircraftDelegate, AircraftTableModel, ListHeader, SortProxy
from . import layout as L
from .theme import style_titlebar, theme
from .tiles import DEFAULT_STYLE, TileManager
from .widgets import ElidedLabel, label

DEFAULTS = {"refresh": 5, "idle_pause": 15, "stale": 90, "tile_style": DEFAULT_STYLE, "labels": True, "sound": True,
            "record_positions": True, "ps_contact": "", "custom_tiles": "",
            "font_family": DEFAULT_FAMILY, "font_size": 0, "theme": "system", "korean_names": True,
            "os_client_id": "", "os_client_secret": "",
            "motion_mode": "b", "motion_delay_ms": 2000, "motion_debug": False, "emergency_watch": True,
            "airports": True, "weather": False,
            # 글자 크기 (%): 메뉴와 버튼 / 목록과 상세 / 지도 이름표. 창이 넓으면 목록, 상세 조금 키움
            "scale_frame": 100, "scale_content": 100, "scale_map": 100, "auto_grow": True}
WATCH_SQUAWKS = ("7700", "7600", "7500")  # 비상, 무선 고장, 납치
SQK_STEP = 5.0  # 이 간격마다 하나씩 → 스쿼크마다 15초에 한 번
UI_VERSION = 4
BACKGROUND_INTERVAL = 30  # 다른 창을 보고 있을 때 새로고침 간격(초)

PLACES = [("한국", 36.0, 127.8, 6.5), ("동아시아", 33.0, 125.0, 4.0), ("유럽", 50.0, 10.0, 4.5),
          ("미국", 39.0, -97.0, 4.0), ("인천공항", 37.46, 126.44, 10.0), ("김포공항", 37.558, 126.79, 11.0),
          ("전 세계", 25.0, 10.0, 2.0)]


def apply_scales(cfg: dict):
    """설정의 구역별 글자 배율(%)을 테마에 넣음. main.py 에서 테마 만들기 전에도 부름."""
    def pct(k):
        try:
            return min(2.0, max(0.7, int(cfg.get(k, 100) or 100) / 100))
        except (TypeError, ValueError):
            return 1.0
    ag = cfg.get("auto_grow", True)
    theme.set_user_scale(pct("scale_frame"), pct("scale_content"), pct("scale_map"),
                         ag in (True, "true", "True", 1, "1"))


def make_icon() -> QIcon:
    """앱 아이콘: 둥근 사각형(맥 앱 아이콘 모양) + 파란 그라데이션 + 흰 비행기."""
    ic = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = size / 64
        r = QRectF(3 * s, 3 * s, 58 * s, 58 * s)
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        g.setColorAt(0, QColor("#4FB0FF"))
        g.setColorAt(1, QColor("#0A64E0"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawRoundedRect(r, 13 * s, 13 * s)
        p.translate(32 * s, 32 * s)
        p.rotate(45)
        p.scale(2.2 * s, 2.2 * s)
        p.setBrush(QColor(255, 255, 255))
        p.setPen(QPen(QColor(0, 40, 110, 60), 0.4))
        p.drawPath(PLANE)
        p.end()
        ic.addPixmap(pm)
    return ic


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ADS-B 비행 추적기")
        self.setWindowIcon(make_icon())
        self.resize(1440, 880)
        self.setUnifiedTitleAndToolBarOnMac(True)

        _sn = os.environ.get("ADSB_SETTINGS_NAME") or "ADSBTracker"  # 시험용: 실제 설정을 안 건드리게
        self.qs = QSettings(_sn, _sn)
        self._migrate()
        self.cfg = {k: self._load(k, v) for k, v in DEFAULTS.items()}

        data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        cache_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
        os.makedirs(data_dir, exist_ok=True)
        os.makedirs(cache_dir, exist_ok=True)
        self.data_dir = data_dir

        self.store = AircraftStore(self)
        self.store.stale_sec = self.cfg["stale"]
        self.live = self.store   # 실시간 데이터는 항상 여기로. 기록 재생 중에는 self.store 가 ReplayStore
        self.replay: ReplayStore | None = None
        self._rec_last: dict[str, float] = {}  # hex → 마지막으로 위치를 기록한 시각 (안 움직이는 비행기도 30초마다)
        self.tiles = TileManager(os.path.join(cache_dir, "tiles"), self)
        self.tiles.set_dark(theme.dark)
        self.tiles.set_style(self.cfg["tile_style"], self.cfg["custom_tiles"])
        self.fetcher = Fetcher(self)
        self.fetcher.opensky.set_credentials(self.cfg["os_client_id"], self.cfg["os_client_secret"])
        self.lookup = Lookup(self)
        self.lookup.planespotters_contact = self.cfg["ps_contact"]
        self.lookup.set_standing(StandingData(os.path.join(data_dir, "standing-data"), self))
        self.recorder: Recorder | None = None
        self.follow = False
        self._syncing_selection = False
        self._emergencies = []
        self._muted = {}  # (hex, squawk) → 이 시각까지 비상 알림 안 띄움
        self.watcher = watch.Watcher()
        self.watcher.patterns = watch.parse(str(self.qs.value("watchlist", "") or ""))

        # ----- 가운데: 지도 (비상 배너, 확대 버튼은 지도 위에 뜸) -----
        self.map = MapView(self.store, self.tiles)
        self.map.show_labels = self.cfg["labels"]
        self.map.show_motion_debug = bool(self.cfg["motion_debug"])
        self.map.show_airports = bool(self.cfg["airports"])
        self.weather = WeatherLayer(self)
        self.weather.changed.connect(self.map.update)
        self.map.weather = self.weather
        if self.cfg["weather"]:
            QTimer.singleShot(2000, lambda: self.weather.set_enabled(True))
        try:  # 내 위치 "lat,lon" (지도 우클릭으로 정함)
            h = [float(x) for x in str(self.qs.value("home", "") or "").split(",")]
            self.map.set_home(h if len(h) == 2 else None, emit=False)
        except ValueError:
            pass
        table_mod.HOME[0] = self.map.home
        self.map.homeChanged.connect(self._on_home)
        if self.cfg["motion_mode"] not in MOTION_MODES:
            self.cfg["motion_mode"] = "b"
        self._apply_motion()
        z = self.qs.value("zoom")
        if z is not None:
            self.map.zoom = float(z)
            self.map.center_lat = float(self.qs.value("lat", 36.5))
            self.map.center_lon = float(self.qs.value("lon", 127.8))
        self.banner = self.map.banner
        self.banner.showRequested.connect(self._show_emergency)
        self.banner.muteRequested.connect(self._mute_emergencies)

        # ----- 왼쪽: 사이드바 (비행기 목록) -----
        self.sidebar = self._build_sidebar()

        # ----- 오른쪽: 인스펙터 (상세 정보) -----
        self.detail = DetailPanel(self.lookup)
        self.detail.routeLine.connect(self.map.set_route_line)
        self.detail.followRequested.connect(self._on_follow_button)
        self.detail.closeRequested.connect(lambda: self.select(None))
        self.detail.set_korean_names(bool(self.cfg["korean_names"]))
        self.detail.names_toggled.connect(self._set_korean_names)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setHandleWidth(1)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.sidebar)
        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.map, 1)
        self.replay_bar = ReplayBar()
        self.replay_bar.hide()
        self.replay_bar.timeChanged.connect(self._replay_seek)
        self.replay_bar.closeRequested.connect(self._stop_replay)
        cl.addWidget(self.replay_bar)
        self.split.addWidget(center)
        self.split.addWidget(self.detail)
        self.center = center
        self.stats_panel = None  # 32:9 같은 아주 긴 화면에서만 만듦
        self.sidebar.setMinimumWidth(240)
        self.detail.setMinimumWidth(290)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setStretchFactor(2, 0)
        self.split.splitterMoved.connect(self._on_split_moved)
        self.split.installEventFilter(self)
        self.setCentralWidget(self.split)

        # ----- 배치 (창 크기 따라. layout.py) -----
        self.side_on = self._load("show_sidebar", True)    # 사용자가 켠/끈 상태 (좁은 창의 서랍과는 따로)
        self.insp_on = self._load("show_inspector", True)
        self._drawer = False          # 좁은 창에서 목록 서랍 열림
        self._tier = None             # 지금 배치 단계
        self._auto_tier = None        # 자동 판단 결과 (줄어들 때 늦게 바뀌게 기억)
        self._density = None
        self.layout_choice = str(self.qs.value("layout_choice", "auto"))
        self.density_choice = str(self.qs.value("density_choice", "auto"))
        self._side_w_user = self._load("side_w", 0) or None   # 경계선을 끌어 정한 너비
        self._insp_w_user = self._load("insp_w", 0) or None
        self._applying = False

        self._build_actions()
        self._build_toolbar()
        self._build_menu()
        theme.fontsChanged.connect(self._on_fonts)
        geo = self.qs.value("geometry")
        if geo is None or not self.restoreGeometry(geo):
            # 처음 켤 때: 지금 모니터의 85% 크기로 가운데
            scr = self.screen().availableGeometry() if self.screen() else None
            if scr is not None:
                w, h = int(scr.width() * 0.85), int(scr.height() * 0.85)
                self.resize(w, h)
                self.move(scr.x() + (scr.width() - w) // 2, scr.y() + (scr.height() - h) // 2)
        self._apply_layout()

        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip("ADS-B 비행 추적기")
            self.tray.show()

        # ----- 연결 -----
        self.map.aircraftClicked.connect(self._on_map_click)
        self.map.userPanned.connect(lambda: self._set_follow(False))
        self.map.viewChanged.connect(self._on_view_changed)
        self.store.updated.connect(self._on_store_updated)
        self.store.emergency.connect(self._on_emergency)
        self.fetcher.finished.connect(self._on_data)
        self.fetcher.failed.connect(self._on_fail)
        theme.changed.connect(self._on_theme)

        self.view_timer = QTimer(self)
        self.view_timer.setSingleShot(True)
        self.view_timer.timeout.connect(self._view_settled)
        # 호출 줄이기 (Flightradar24 방식 참고):
        #  - 데이터는 '새로고침 간격'마다만 받고, 그 사이는 속도/방향으로 위치를 추정해 부드럽게 움직임
        #  - 창을 최소화하면 멈춤, 다른 창을 보고 있으면 느리게, 오래 손 안 대면 멈춤
        #  - 화면보다 조금 넓게 받아 두고, 살짝 움직이거나 확대만 하면 다시 안 받음
        self.refresh_timer = QTimer(self)  # 1초마다 '지금 받을 때인지'만 판단
        self.refresh_timer.timeout.connect(self._tick)
        self.refresh_timer.start(1000)
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._animate)
        self.anim_timer.start(250)
        # 전 세계 비상 스쿼크 감시: 5초마다 7700 → 7600 → 7500 하나씩 (스쿼크마다 15초에 한 번)
        # 창을 내려도, 오래 손을 안 대도 계속 (그때 알림이 제일 필요함). adsb.fi 1분에 12회 추가
        self._sqk_i = 0
        self._sqk_ok = 0.0       # 마지막으로 성공한 시각
        self._sqk_busy = False
        self.sqk_timer = QTimer(self)
        self.sqk_timer.timeout.connect(self._scan_emergency)
        self.sqk_timer.start(int(SQK_STEP * 1000))
        QTimer.singleShot(3000, self._scan_emergency)
        self._last_full_advance = 0.0
        self._last_fetch_view = None
        self._pending_fetch = False
        self._last_fetch_time = 0.0
        self._last_input = time.time()
        self._coverage = None   # (lat, lon, 반경해리, 받은 시각, 군용기모드) 마지막으로 받은 범위
        self._cov_pending = None
        self._fetch_state = "active"
        self.map.installEventFilter(self)
        QApplication.instance().applicationStateChanged.connect(self._on_app_state)
        self._snap_busy = False
        self._snap_tried = 0.0
        QTimer.singleShot(300, self.fetch_now)
        QTimer.singleShot(1500, self._request_snapshot)  # 켤 때 전 세계 한 번 (미리보기용)

    # ---------- 설정 ----------
    def _load(self, key, default):
        v = self.qs.value(key, default)
        if isinstance(default, bool):
            return v in (True, "true", "True", 1, "1")
        if isinstance(default, int):
            try:
                return int(v)
            except (TypeError, ValueError):
                return default
        return v if v is not None else default

    def _migrate(self):
        """예전 버전 설정 정리: 다크 지도가 기본값이던 걸 '자동'으로 (한 번만)."""
        try:
            ver = int(self.qs.value("ui_version", 1))
        except (TypeError, ValueError):
            ver = 1
        if ver < 2:
            if self.qs.value("tile_style") == "osm_dark":
                self.qs.setValue("tile_style", "auto")
        if ver < 3:
            # 예전 기본값 5초는 호출이 너무 많아서 adsb.lol 하루 한도를 금방 씀 → 10초로
            try:
                if int(self.qs.value("refresh", 10)) < 10:
                    self.qs.setValue("refresh", 10)
            except (TypeError, ValueError):
                self.qs.setValue("refresh", 10)
        if ver < 4:
            # 10초는 너무 느리다는 의견 → 기본 5초 (adsb.fi 는 초당 1회라 충분). 직접 바꾼 값은 그대로
            if str(self.qs.value("refresh", 10)) == "10":
                self.qs.setValue("refresh", 5)
        if ver < UI_VERSION:
            self.qs.setValue("ui_version", UI_VERSION)

    # ---------- 화면 구성 ----------
    def _build_sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("Sidebar")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 10, 0, 0)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(18, 0, 10, 4)
        head.setSpacing(6)
        head.addWidget(label("화면 안 비행기", role="t3"))
        self.list_label = label("", role="label", tone="tertiary")
        head.addWidget(self.list_label)
        head.addStretch(1)
        self.sort_btn = QToolButton()
        self.sort_btn.setObjectName("SortButton")
        self.sort_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.sort_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.sort_btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)  # 글자 오른쪽에 ⌃⌄
        self.sort_btn.setIconSize(QSize(11, 11))
        self.sort_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sort_btn.setToolTip("정렬 기준")
        theme.bind_icon(self.sort_btn, "chevron.up.chevron.down", size=11)
        menu = QMenu(self.sort_btn)
        grp = QActionGroup(menu)
        try:
            cur = int(self.qs.value("sort", 0))
        except (TypeError, ValueError):
            cur = 0
        cur = cur if 0 <= cur < len(SORTS) else 0
        for i, (name, _, _) in enumerate(SORTS):
            a = menu.addAction(name)
            a.setCheckable(True)
            a.setChecked(i == cur)
            grp.addAction(a)
            a.triggered.connect(lambda _=False, n=i: self._set_sort(n))
        self.sort_btn.setMenu(menu)
        head.addWidget(self.sort_btn)
        lay.addLayout(head)

        self.model = AircraftTableModel(self)
        self.proxy = SortProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = QListView()
        self.table.setObjectName("AircraftList")
        self.table.setModel(self.proxy)
        self.delegate = AircraftDelegate(self.table)
        self.table.setItemDelegate(self.delegate)
        self.table.setUniformItemSizes(True)
        self.table.setMouseTracking(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.selectionModel().selectionChanged.connect(self._on_table_select)
        self.table.doubleClicked.connect(lambda _: self._center_selected(follow=True))
        self.list_header = ListHeader(self.table)  # 목록이 넓을 때만 (기종, 거리 칸 제목)
        self.list_header.hide()
        lay.addWidget(self.list_header)
        lay.addWidget(self.table, 1)
        self._set_sort(cur, save=False)

        # 아래: 데이터 상태 (작게)
        sep = QFrame()
        sep.setObjectName("RowSep")
        sep.setFixedHeight(1)
        lay.addWidget(sep)
        foot = QVBoxLayout()
        foot.setContentsMargins(16, 7, 14, 9)
        foot.setSpacing(1)
        self.status_src = ElidedLabel("준비")
        self.status_src.setProperty("role", "sub")
        self.status_cnt = label("", role="label")
        self.status_cnt.setTextFormat(Qt.TextFormat.RichText)
        foot.addWidget(self.status_cnt)
        foot.addWidget(self.status_src)
        lay.addLayout(foot)
        return side

    def _set_sort(self, i, save=True):
        name, col, order = SORTS[i]
        self.proxy.sort(col, order)
        self.sort_btn.setText(name)
        if save:
            self.qs.setValue("sort", i)

    def _action(self, text, icon=None, shortcut=None, checkable=False, checked_key="accent", tip=None):
        a = QAction(text, self)
        if icon:
            theme.bind_icon(a, icon, checked_key if checkable else None)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        a.setCheckable(checkable)
        if tip or shortcut:
            sc = QKeySequence(shortcut).toString(QKeySequence.SequenceFormat.NativeText) if shortcut else ""
            a.setToolTip(f"{tip or text}" + (f"  ({sc})" if sc else ""))
        return a

    def _build_actions(self):
        self.act_sidebar = self._action("사이드바", "sidebar.left", "Ctrl+Alt+S", True, "label2",
                                        "사이드바 보기/가리기")
        self.act_sidebar.toggled.connect(self._toggle_sidebar)
        self.act_inspector = self._action("인스펙터", "sidebar.right", "Ctrl+Alt+I", True, "label2",
                                          "인스펙터(상세 정보) 보기/가리기")
        self.act_inspector.toggled.connect(self._toggle_inspector)
        self.cb_mil = self._action("군용기", "shield", "Ctrl+1", True, tip="군용기만 보기")
        self.cb_mil.toggled.connect(self._on_mil)
        self.cb_trails = self._action("항적", "point.topleft.down.curvedto.point.bottomright.up", "Ctrl+2", True,
                                      tip="모든 비행기 항적 보기")
        self.cb_trails.toggled.connect(self._on_trails)
        self.cb_follow = self._action("따라가기", "location", "Ctrl+3", True, tip="선택한 비행기 따라가기")
        self.cb_follow.toggled.connect(self._set_follow)
        self.cb_record = self._action("기록", "record.circle", "Ctrl+R", True, "red", "기록 저장 (SQLite)")
        self.cb_record.toggled.connect(self._on_record)
        self.act_refresh = self._action("새로고침", "arrow.clockwise", "F5", tip="지금 새로고침")
        self.act_refresh.triggered.connect(lambda: self.fetch_now(force=True))
        self.act_settings = self._action("설정…", None, "Ctrl+,")
        self.act_settings.setMenuRole(QAction.MenuRole.PreferencesRole)
        self.act_settings.triggered.connect(self._open_settings)
        self.act_find = self._action("검색", None, "Ctrl+F")
        self.act_find.triggered.connect(self._focus_search)
        self.act_zoom_in = self._action("확대", None, "Ctrl+=")
        self.act_zoom_in.triggered.connect(lambda: self.map.zoom_at(QPointF(self.map.width() / 2,
                                                                            self.map.height() / 2), 1))
        self.act_zoom_out = self._action("축소", None, "Ctrl+-")
        self.act_zoom_out.triggered.connect(lambda: self.map.zoom_at(QPointF(self.map.width() / 2,
                                                                             self.map.height() / 2), -1))
        self.act_deselect = self._action("선택 해제", None, "Esc")
        self.act_deselect.triggered.connect(self._escape)
        for a in (self.act_find, self.act_deselect):
            self.addAction(a)

    def _build_toolbar(self):
        tb = QToolBar("도구 막대")
        tb.setObjectName("MainToolbar")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setIconSize(QSize(18, 18))
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        tb.toggleViewAction().setVisible(False)
        tb.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.addToolBar(tb)
        self.toolbar = tb

        def spacer(w=None):
            s = QWidget()
            if w:
                s.setFixedWidth(w)
            else:
                s.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            s.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            return s

        # 앞쪽: 사이드바 버튼 + 제목
        tb.addAction(self.act_sidebar)
        tb.addWidget(spacer(6))
        title = label("ADS-B 비행 추적기", weight="bold")
        self.tb_title = tb.addWidget(title)
        tb.addWidget(spacer())
        # 가운데: 자주 쓰는 켜고 끄기 (아이콘 + 글자. 창이 좁으면 아이콘만)
        self._tb_toggles = []
        for a in (self.cb_mil, self.cb_trails, self.cb_follow, self.cb_record):
            tb.addAction(a)
            btn = tb.widgetForAction(a)
            self._tb_toggles.append(btn)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setObjectName("ToggleButton")
        self.toolbar_record_btn = tb.widgetForAction(self.cb_record)
        self.toolbar_record_btn.setProperty("tint", "red")
        tb.addWidget(spacer())
        # 뒤쪽: 새로고침, 검색, 인스펙터 버튼
        tb.addAction(self.act_refresh)
        tb.addWidget(spacer(6))
        self.search = QLineEdit()
        self.search.setObjectName("SearchField")
        self.search.setPlaceholderText("검색")
        self.search.setToolTip("편명, 등록번호, ICAO 코드, 기종, 스쿼크\nEnter: 찾아서 따라가기 (화면에 없으면 전 세계에서)")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(230)
        self._search_icon = self.search.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        theme.bind_icon(self._search_icon, "magnifyingglass", size=14, color_key="label2")
        self.search.textChanged.connect(self._on_search_text)
        self.search.returnPressed.connect(self._on_search_enter)
        tb.addWidget(self.search)
        tb.addWidget(spacer(6))
        tb.addAction(self.act_inspector)
        for a in (self.act_sidebar, self.act_refresh, self.act_inspector):
            tb.widgetForAction(a).setCursor(Qt.CursorShape.PointingHandCursor)

    def _build_menu(self):
        m = self.menuBar().addMenu("파일")
        m.addAction(self.act_settings)
        m.addSeparator()
        m.addAction(self.cb_record)
        a = m.addAction("기록 재생…", self._start_replay)
        a.setShortcut(QKeySequence("Ctrl+Shift+R"))
        a = m.addAction("본 비행기 목록 CSV로 내보내기…")
        a.triggered.connect(lambda: self._export("sightings"))
        a = m.addAction("위치 기록 CSV로 내보내기…")
        a.triggered.connect(lambda: self._export("positions"))
        a = m.addAction("움직임 분석 CSV로 내보내기…")
        a.triggered.connect(self._export_motion)
        a = m.addAction("기록 폴더 열기")
        a.triggered.connect(self._open_data_dir)
        m.addSeparator()
        a = m.addAction("끝내기")
        a.setShortcut(QKeySequence("Ctrl+Q"))
        a.setMenuRole(QAction.MenuRole.QuitRole)
        a.triggered.connect(self.close)

        v = self.menuBar().addMenu("보기")
        v.addAction(self.act_sidebar)
        v.addAction(self.act_inspector)
        # 배치, 밀도: 기본은 창 크기 따라 자동. 고르면 그걸 계속 씀
        self.act_layout, self.act_density = {}, {}
        for title, items, store, key in (("배치", L.LAYOUTS, self.act_layout, "layout_choice"),
                                         ("목록 밀도", L.DENSITIES, self.act_density, "density_choice")):
            sm = v.addMenu(title)
            grp = QActionGroup(sm)
            cur = getattr(self, key)
            for i, (k, name) in enumerate(items):
                a = sm.addAction(name)
                a.setCheckable(True)
                a.setChecked(k == cur)
                grp.addAction(a)
                a.triggered.connect(lambda _=False, kk=k, kn=key: self._set_layout_choice(kn, kk))
                store[k] = a
                if i == 0:
                    sm.addSeparator()
        a = v.addAction("패널 너비 자동으로")
        a.setToolTip("목록, 상세 경계선을 끌어 바꾼 너비를 지우고 창 너비에 맞춤")
        a.triggered.connect(self._reset_panel_widths)
        v.addSeparator()
        for a in (self.cb_mil, self.cb_trails, self.cb_follow):
            v.addAction(a)
        self._build_filter_menu(v.addMenu("필터"))
        self.act_airports = v.addAction("공항 표시")
        self.act_airports.setCheckable(True)
        self.act_airports.setChecked(bool(self.cfg["airports"]))
        self.act_airports.setShortcut(QKeySequence("Ctrl+Shift+A"))
        self.act_airports.toggled.connect(self._set_airports)
        self.act_weather = v.addAction("날씨 레이더 (RainViewer)")
        self.act_weather.setCheckable(True)
        self.act_weather.setChecked(bool(self.cfg["weather"]))
        self.act_weather.setShortcut(QKeySequence("Ctrl+Shift+D"))
        self.act_weather.toggled.connect(self._set_weather)
        a = v.addAction("관심 목록…", self._ask_watchlist)
        a.setShortcut(QKeySequence("Ctrl+Shift+W"))
        a = v.addAction("통계 (대략)…", self._show_stats)
        a.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.act_korean = v.addAction("노선 도시 이름 한국어로")
        self.act_korean.setCheckable(True)
        self.act_korean.setChecked(bool(self.cfg["korean_names"]))
        self.act_korean.setShortcut(QKeySequence("Ctrl+K"))
        self.act_korean.toggled.connect(self._set_korean_names)
        mm = v.addMenu("움직임 방식")
        self._motion_group = QActionGroup(self)
        self._motion_group.setExclusive(True)
        self.act_motion = {}
        for i, (k, name) in enumerate(MOTION_MODES.items()):
            a = mm.addAction(name)
            a.setCheckable(True)
            a.setChecked(k == self.cfg["motion_mode"])
            a.setShortcut(QKeySequence(f"Ctrl+Alt+{i + 1}"))
            a.triggered.connect(lambda _=False, k=k: self._set_motion_mode(k))
            self._motion_group.addAction(a)
            self.act_motion[k] = a
        self.act_motion_debug = v.addAction("움직임 분석")
        self.act_motion_debug.setCheckable(True)
        self.act_motion_debug.setChecked(bool(self.cfg["motion_debug"]))
        self.act_motion_debug.setShortcut(QKeySequence("Ctrl+Shift+M"))
        self.act_motion_debug.toggled.connect(self._set_motion_debug)
        v.addSeparator()
        v.addAction(self.act_refresh)
        v.addAction(self.act_find)
        v.addSeparator()
        v.addAction(self.act_zoom_in)
        v.addAction(self.act_zoom_out)
        mode = v.addMenu("화면 모드")
        grp = QActionGroup(mode)
        self._mode_actions = {}
        for key, name in (("system", "시스템 설정 따르기"), ("light", "라이트"), ("dark", "다크")):
            a = mode.addAction(name)
            a.setCheckable(True)
            a.setChecked(theme.mode == key)
            grp.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self._set_theme(k))
            self._mode_actions[key] = a

        g = self.menuBar().addMenu("이동")
        for name, lat, lon, z in PLACES:
            a = g.addAction(name)
            a.triggered.connect(lambda _=False, la=lat, lo=lon, zz=z: self.map.center_on(la, lo, zz))

        h = self.menuBar().addMenu("도움말")
        a = h.addAction("정보")
        a.setMenuRole(QAction.MenuRole.AboutRole)
        a.triggered.connect(self._about)

    def _toggle_sidebar(self, on):
        if self._applying:
            return
        if self._tier == "narrow":   # 좁은 창: 서랍만 열고 닫음 (평소 설정은 그대로)
            self._drawer = on
        else:
            self.side_on = on
            self.qs.setValue("show_sidebar", on)
        self._apply_layout()

    def _toggle_inspector(self, on):
        if self._applying:
            return
        self.insp_on = on
        self.qs.setValue("show_inspector", on)
        self._apply_layout()

    # ---------- 창 크기 따라 배치 (layout.py) ----------
    def _set_layout_choice(self, key, value):
        setattr(self, key, value)
        self.qs.setValue(key, value)
        self._apply_layout()

    def _reset_panel_widths(self):
        self._side_w_user = self._insp_w_user = None
        self.qs.remove("side_w")
        self.qs.remove("insp_w")
        self._apply_layout()

    def _on_split_moved(self, *_):
        """경계선을 끌면 그 너비를 기억 (다음에 켤 때도). 보기 → 패널 너비 자동으로 하면 지움."""
        if self._applying:
            return
        sizes = self.split.sizes()
        i = self.split.indexOf(self.sidebar)
        if i >= 0 and self.sidebar.isVisible():
            self._side_w_user = sizes[i]
            self.qs.setValue("side_w", sizes[i])
        i = self.split.indexOf(self.detail)
        if i >= 0 and self.detail.isVisible():
            self._insp_w_user = sizes[i]
            self.qs.setValue("insp_w", sizes[i])
        self._update_list_mode()

    def _dock(self, w, after=None):
        """splitter 안으로 (after 위젯 바로 뒤, 없으면 맨 앞)."""
        if self.split.indexOf(w) >= 0:
            return
        w.setProperty("floating", False)
        w.setProperty("drawer", False)
        self.split.insertWidget(self.split.indexOf(after) + 1 if after is not None else 0, w)
        w.style().unpolish(w)
        w.style().polish(w)

    def _float(self, w, prop):
        """지도 위에 뜨게 (center 위젯의 자식으로)."""
        if w.parent() is self.center:
            return
        w.setParent(self.center)
        w.setProperty(prop, True)
        w.style().unpolish(w)
        w.style().polish(w)

    def _apply_layout(self):
        """창 크기(논리 크기)로 배치 단계, 밀도, 패널 너비, 글자 키움을 정해서 적용."""
        if self._applying or not hasattr(self, "act_sidebar"):
            return
        self._applying = True
        try:
            w, h = self.width(), self.height()
            self._auto_tier = L.pick_tier(w, h, self._auto_tier)
            tier = L.apply_choice(self._auto_tier, self.layout_choice, w)
            theme.set_grow(L.content_grow(w))
            if tier != self._tier:
                if tier == "narrow" or self._tier == "narrow":
                    self._drawer = False
                self._tier = tier
                # 목록: 좁으면 서랍, 아니면 왼쪽 칸
                if tier == "narrow":
                    self._float(self.sidebar, "drawer")
                else:
                    self._dock(self.sidebar)
                # 상세: 3칸 이상이면 오른쪽 칸, 아니면 지도 위 카드
                if tier in ("wide", "xwide", "ultra"):
                    self._dock(self.detail, self.center)
                else:
                    self._float(self.detail, "floating")
                # 통계: 32:9 같은 아주 긴 화면만
                if tier == "ultra":
                    if self.stats_panel is None:
                        from .stats import StatsPanel
                        self.stats_panel = StatsPanel(
                            lambda: [a for a in self.store.aircraft.values()
                                     if self.map.passes_filter(a) and self.map.is_visible(a, 0)],
                            self._airline_name)
                    self.split.addWidget(self.stats_panel)
                    self.stats_panel.show()
                elif self.stats_panel is not None:
                    self.stats_panel.hide()
                self.detail.set_two_columns(tier == "ultra")
            # 도구 막대: 좁으면 켜고 끄기 버튼을 아이콘만, 제목 숨김
            narrow_tb = w < 1100
            for b in self._tb_toggles:
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if narrow_tb
                                     else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.tb_title.setVisible(w >= 960)
            self.search.setFixedWidth(int((160 if narrow_tb else 230) * theme.zone("frame") / 0.93))

            side_w, insp_w, stats_w = L.panel_widths(w, tier, self.side_on, self.insp_on, self._side_w_user,
                                                     self._insp_w_user, theme.user_scale.get("content", 1.0))
            self._side_w, self._insp_w = side_w, insp_w
            docked_insp = tier in ("wide", "xwide", "ultra")
            if tier == "narrow":
                self.sidebar.setVisible(self._drawer)
            else:
                self.sidebar.setVisible(self.side_on)
            self.detail.setVisible(self.insp_on and (docked_insp or bool(self.map.selected)))
            for act, on in ((self.act_sidebar, self.sidebar.isVisible() if tier != "narrow" else self._drawer),
                            (self.act_inspector, self.insp_on)):
                act.setChecked(on)
            self._stats_w = stats_w
            self._resize_split()
            self._place_overlays()
            # 목록 밀도 (세로 따라)
            dens = L.pick_density(h, self.density_choice)
            if dens != self._density:
                self._density = dens
                self.delegate.density = dens
                self._relayout_list()
            for k, a in self.act_layout.items():
                a.setChecked(k == self.layout_choice)
            for k, a in self.act_density.items():
                a.setChecked(k == self.density_choice)
        finally:
            self._applying = False
        self._update_list_mode()

    def _resize_split(self):
        """칸 너비 적용 (splitter 순서대로). splitter 자체 크기가 바뀔 때도 다시 부름
        (창 resizeEvent 시점엔 splitter 가 아직 옛 크기라서)."""
        if not hasattr(self, "_side_w"):
            return
        sizes = []
        for i in range(self.split.count()):
            wd = self.split.widget(i)
            if wd is self.sidebar:
                sizes.append(self._side_w if not wd.isHidden() else 0)
            elif wd is self.detail:
                sizes.append(self._insp_w if not wd.isHidden() else 0)
            elif wd is self.stats_panel:
                sizes.append(self._stats_w if not wd.isHidden() else 0)
            else:
                sizes.append(0)
        ci = self.split.indexOf(self.center)
        sizes[ci] = max(200, self.split.width() - sum(sizes))
        was = self._applying
        self._applying = True
        self.split.setSizes(sizes)
        self._applying = was

    def _place_overlays(self):
        """좁은 창에서 지도 위에 뜨는 목록 서랍, 상세 카드 위치."""
        m = self.map.geometry()
        if self.sidebar.parent() is self.center:
            sw = int(min(self._side_w, m.width() * 0.85))
            self.sidebar.setGeometry(m.x(), m.y(), sw, m.height())
            self.sidebar.raise_()
        if self.detail.parent() is self.center:
            gap = 12
            cw = int(min(self._insp_w, m.width() - gap * 2))
            if m.height() > m.width() * 1.2:  # 세로로 긴 지도: 아래쪽에 가로로 넓은 카드
                cw = m.width() - gap * 2
                ch = int(m.height() * 0.45)
                self.detail.setGeometry(m.x() + gap, m.bottom() - ch - gap, cw, ch)
            elif self._tier == "narrow":  # 아래쪽 카드
                ch = int(m.height() * 0.55)
                self.detail.setGeometry(m.right() - cw - gap, m.bottom() - ch - gap, cw, ch)
            else:                       # 오른쪽에 세로로 긴 카드
                self.detail.setGeometry(m.right() - cw - gap, m.y() + gap, cw, m.height() - gap * 2)
            self.detail.raise_()

    def _update_list_mode(self):
        """목록이 충분히 넓으면 기종, 거리 칸을 따로 그림."""
        cols = self.sidebar.isVisible() and L.list_columns(self.sidebar.width(), theme.zone("content"))
        if cols != self.delegate.cols:
            self.delegate.cols = cols
            self.table.viewport().update()
        self.list_header.setVisible(cols)
        self.list_header.update()

    def _relayout_list(self):
        self.table.setUniformItemSizes(False)
        self.table.setUniformItemSizes(True)
        self.table.doItemsLayout()
        self.table.viewport().update()

    def _on_fonts(self):
        """창 너비 따라 본문 글자가 커지거나 작아졌을 때."""
        self.list_header.updateGeometry()
        self._relayout_list()
        self.map.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_layout()

    def _focus_search(self):
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def _escape(self):
        if self.search.hasFocus() and self.search.text():
            self.search.clear()
        elif self._drawer:
            self._drawer = False
            self._apply_layout()
        elif self.map.selected:
            self.select(None)

    def _set_theme(self, mode):
        self.cfg["theme"] = mode
        self.qs.setValue("theme", mode)
        theme.set_mode(mode)

    def _on_theme(self):
        self.tiles.set_dark(theme.dark)
        a = getattr(self, "_mode_actions", {}).get(theme.mode)
        if a is not None:
            a.setChecked(True)
        self.table.viewport().update()
        self.map.update()
        self._refresh_table()
        style_titlebar(self)

    def showEvent(self, e):
        super().showEvent(e)
        style_titlebar(self)

    # ---------- 데이터 ----------
    def fetch_now(self, force=False):
        if self.replay is not None:
            return  # 기록 재생 중에는 안 받음
        if self.fetcher.busy:
            if force:
                self._pending_fetch = True  # 지금 조회가 끝나면 바뀐 화면으로 다시 조회
            return
        self._pending_fetch = False
        view = self.map.view_info()
        if not view["military"] and view["radius_nm"] > 250 and not force:
            # 넓은 화면(OpenSky / 여러 구역)은 호출 한도 때문에 천천히. 전 세계 조회 1번 = 4크레딧
            # 익명(하루 400): 60초마다면 1시간 40분에 하루치 끝 → 120초
            # 계정(하루 4000): 30초마다 = 시간당 480크레딧 → 하루 8시간 넘게 켜 둬도 됨
            if self.fetcher.opensky.active:
                min_gap = 30 if view["world"] else 10
            else:
                min_gap = 120 if view["world"] else (30 if view["radius_nm"] > 900 else 10)
            if time.time() - self._last_fetch_time < min_gap:
                return
        self._last_fetch_time = time.time()
        if not view["military"] and view["radius_nm"] <= MAX_RADIUS_NM:
            # 화면보다 35% 넓게 받아 둠 → 조금 움직이거나 확대해도 다시 안 받아도 됨 (응답이 조금 커지는 대신 호출 수가 줄어듦)
            view = dict(view)
            view["radius_nm"] = min(MAX_RADIUS_NM, view["radius_nm"] * 1.35 + 5)
        self._cov_pending = (view["center"][0], view["center"][1], view["radius_nm"], time.time(),
                             view["military"], view["world"])
        self._last_fetch_view = view
        self.fetcher.fetch(view)

    def _on_view_changed(self):
        self._touch()
        self.view_timer.start(700)
        self._refresh_table()

    def _view_settled(self):
        self._save_view()
        if self.replay is not None:
            return
        if self._view_covered():
            return  # 이미 받아 둔 범위 안 → 다음 정기 새로고침까지 기다림
        if self.store.snapshot_age() < SNAPSHOT_MAX_AGE and not self.map.military_only:
            # 새 지역: 받아 둔 전 세계 미리보기를 흐리게 보여 주고, 새 데이터는 다음 정기 새로고침 때 받음
            # → 여기저기 둘러봐도 호출이 새로고침 간격에 한 번으로 묶임
            self.map.update()
            return
        self._request_snapshot()  # 미리보기가 없거나 10분 넘었으면 새로 (10분에 한 번까지만)
        self.fetch_now(force=True)

    def _request_snapshot(self):
        """전 세계를 한 번에 받아 미리보기로 깔아 둠 (OpenSky 4크레딧, 10분에 한 번까지)."""
        now = time.time()
        if self._snap_busy or now - self._snap_tried < SNAPSHOT_MAX_AGE or self._state() in ("idle", "hidden"):
            return
        self._snap_busy, self._snap_tried = True, now

        def done(items, note):
            self._snap_busy = False
            if items:
                self.live.set_snapshot(items)
                self.map.update()
            else:
                print("snapshot:", note)

        self.fetcher.snapshot(done)

    def _view_covered(self) -> bool:
        # 지금 받는 중이면 그 범위로 판단 (끝나면 덮일 화면을 또 요청하지 않게)
        cov = self._cov_pending if self.fetcher.busy else self._coverage
        if not cov:
            return False
        lat, lon, r, t, mil, world = cov
        if time.time() - t > self._interval():
            return False
        v = self.map.view_info()
        if v["military"] or mil:
            return v["military"] == mil  # 군용기 모드는 원래 전 세계를 한 번에 받음
        if world:
            return True
        if v["world"] or v["radius_nm"] > MAX_RADIUS_NM:
            return False
        return haversine_nm(lat, lon, *v["center"]) + v["radius_nm"] <= r

    # ---------- 호출 줄이기: 언제 받을지 ----------
    def _state(self) -> str:
        if self.isMinimized() or not self.isVisible():
            return "hidden"
        idle = self.cfg.get("idle_pause", 15)
        if idle and time.time() - self._last_input > idle * 60:
            return "idle"
        if QApplication.applicationState() != Qt.ApplicationState.ApplicationActive:
            return "background"
        return "active"

    def _interval(self) -> float:
        base = max(3, self.cfg["refresh"])
        return max(BACKGROUND_INTERVAL, base) if self._state() == "background" else base

    def _tick(self):
        st = self._state()
        if st != self._fetch_state:
            prev, self._fetch_state = self._fetch_state, st
            if st == "idle":
                self.status_src.setText(f"{self.cfg['idle_pause']}분 동안 조작이 없어 업데이트를 멈췄어요 · "
                                        "지도를 움직이거나 클릭하면 다시 시작")
            elif st == "hidden":
                self.status_src.setText("창이 내려가 있어 업데이트를 멈췄어요")
            elif prev in ("idle", "hidden"):
                self.fetch_now(force=True)  # 돌아오자마자 최신으로
                return
        if st in ("idle", "hidden"):
            return
        if time.time() - self._last_fetch_time >= self._interval() - 0.05:
            self.fetch_now()

    def _animate(self):
        """받은 데이터 사이를 속도/방향으로 메워 비행기를 움직임.
        다시 그리는 간격 = 빠른 비행기(250m/s)가 화면에서 반 픽셀 움직이는 시간 (최소 33ms = 초당 30번).
        멀리서 보면 거의 안 움직이니 드물게, 확대하면 자주. 그리는 게 무거우면(비행기가 아주 많으면) 자동으로 늦춤."""
        m_per_px = 156543.03 * max(0.05, math.cos(math.radians(self.map.center_lat))) / (2 ** self.map.zoom)
        px_per_s = 250.0 / m_per_px
        want = int(max(33, min(1000, 500.0 / max(px_per_s, 0.01))))
        want = int(min(1000, max(want, self.map.paint_ms * 3)))  # 그리기에 쓰는 시간이 1/3을 넘지 않게
        if abs(self.anim_timer.interval() - want) > 5:
            self.anim_timer.setInterval(want)
        if self._fetch_state in ("idle", "hidden") or not self.store.aircraft or self.replay is not None:
            return
        now = time.time()
        if now - self._last_full_advance >= 1.0:
            self._last_full_advance = now
            self.store.advance(now)  # 1초에 한 번은 전부 (목록의 거리 등)
        else:
            only = set(self.map._screen_pos)  # 평소엔 화면에 보이는 것만 계산
            if self.map.selected:
                only.add(self.map.selected)
            self.store.advance(now, only)
        if self.follow and self.map.selected:
            ac = self.store.aircraft.get(self.map.selected)
            if ac:
                self.map.center_lat, self.map.center_lon = ac.lat, ac.lon
        self.map.update()

    def _touch(self):
        was_idle = getattr(self, "_fetch_state", None) == "idle"
        self._last_input = time.time()
        if was_idle:
            self._tick()

    def _on_app_state(self, state):
        if state == Qt.ApplicationState.ApplicationActive:
            self._touch()
        self._tick()

    def eventFilter(self, obj, ev):
        if obj is self.map and ev.type() == QEvent.Type.Resize and self._tier is not None:
            self._place_overlays()
        if obj is self.split and ev.type() == QEvent.Type.Resize:
            self._resize_split()
            self._update_list_mode()
            return False
        if obj is self.map and ev.type() in (QEvent.Type.Enter, QEvent.Type.MouseButtonPress,
                                             QEvent.Type.Wheel, QEvent.Type.KeyPress):
            self._touch()
        return False

    def _on_data(self, items, desc):
        self._coverage = cov = self._cov_pending
        if cov:
            self.map.live_cover = None if cov[4] else (cov[0], cov[1], cov[2], cov[5])
            if cov[5] and not cov[4] and desc.startswith("OpenSky"):
                self.live.set_snapshot(items)  # 전 세계 화면에서 받은 건 미리보기로도 씀 (추가 호출 없음)
        moved = self.live.ingest(items, desc.split(" | ")[0])
        if self.replay is not None:
            return  # 재생 시작 직전에 보낸 요청이 늦게 온 것 → 실시간 store 에만 넣고 화면은 그대로
        self._check_watch()
        if self.recorder is not None:
            try:
                now = time.time()
                visible = [a for a in self.live.aircraft.values() if a.last_seen >= now - 2]
                pos = None
                if self.cfg["record_positions"]:
                    # 움직인 비행기 + 안 움직인 비행기(지상 등)도 30초마다 한 번 → 재생할 때 장면이 비지 않게
                    pos = list(moved)
                    got = {a.hex for a in moved}
                    pos += [a for a in visible if a.hex not in got and a.fix_time > 0
                            and now - self._rec_last.get(a.hex, 0) >= 30]
                    for a in pos:
                        self._rec_last[a.hex] = now
                    if len(self._rec_last) > 20000:
                        self._rec_last = {h: t for h, t in self._rec_last.items() if now - t < 120}
                self.recorder.record(visible, pos)
            except Exception as e:
                self.status_src.setText(f"기록 저장 오류: {e}")
        msg = f"{time.strftime('%H:%M:%S')}  받은 비행기 {len(items)}대  |  출처: {desc}"
        st = self._state()
        if st == "idle":
            msg += "  |  조작이 없어 업데이트 멈춤"
        elif st == "hidden":
            msg += "  |  창이 내려가 있어 업데이트 멈춤"
        self.status_src.setText(msg)
        self._run_pending()

    def _on_fail(self, msg):
        self.status_src.setText(f"{time.strftime('%H:%M:%S')}  데이터 실패: {msg}")
        self._run_pending()

    def _run_pending(self):
        if not self._pending_fetch:
            return
        if self._state() in ("idle", "hidden") or self._view_covered():
            self._pending_fetch = False  # 멈춘 상태거나 방금 받은 범위 안이면 다시 안 받음
            return
        QTimer.singleShot(400, lambda: self.fetch_now(force=True))

    def _on_store_updated(self):
        sel = self.store.aircraft.get(self.map.selected) if self.map.selected else None
        if self.map.selected and sel is None:
            self.select(None)
        elif sel is not None:
            self.detail.set_aircraft(sel)
            if self.follow:
                self.map.center_lat, self.map.center_lon = sel.lat, sel.lon
                self.map.update()
        self._refresh_table()

    def _refresh_table(self):
        rows = [a for a in self.store.aircraft.values() if self.map.passes_filter(a) and self.map.is_visible(a, 0)]
        self._syncing_selection = True
        self.model.set_rows(rows)
        if self.map.selected:
            self._select_row(self.map.selected)
        self._syncing_selection = False
        total = len(self.store.aircraft)
        self.list_label.setText(f"{len(rows):,}")
        rec = (f"&nbsp;&nbsp;<span style='color:{theme.c('red_text').name()}'>● 기록 중</span>"
               if self.recorder else "")
        flt = (f"&nbsp;&nbsp;<span style='color:{theme.c('orange_text').name()}'>● 필터 켜짐 (Ctrl+Shift+F 끄기)</span>"
               if self.map.filter_active() else "")
        self.status_cnt.setText(f"추적 중 {total:,}대{self._watch_text()}{rec}{flt}")

    def _select_row(self, hex_):
        for r in range(self.proxy.rowCount()):
            idx = self.proxy.index(r, 0)
            if idx.data(Qt.ItemDataRole.UserRole + 1) == hex_:
                self.table.selectionModel().select(
                    idx, QItemSelectionModel.SelectionFlag.ClearAndSelect)
                self.table.selectionModel().setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.NoUpdate)
                return
        self.table.clearSelection()

    # ---------- 선택 / 따라가기 ----------
    def select(self, hex_):
        self._touch()
        self.map.selected = hex_
        ac = self.store.aircraft.get(hex_) if hex_ else None
        self.detail.set_aircraft(ac)
        self._syncing_selection = True
        if hex_:
            self._select_row(hex_)
            self._load_history(hex_)
        else:
            self.table.clearSelection()
            self._set_follow(False)
        self._syncing_selection = False
        self.map.update()
        if self.detail.parent() is self.center:  # 지도 위 카드는 선택했을 때만 보임
            self._apply_layout()

    def _load_history(self, hex_):
        """처음 잡기 전 경로를 한 번 받아 항적 앞에 붙임 (실시간일 때만, 비행기마다 한 번)."""
        if self.replay is not None or self.store is not self.live:
            return
        done = getattr(self, "_hist_done", None)
        if done is None:
            done = self._hist_done = set()
        if hex_ in done:
            return
        done.add(hex_)

        def got(pts):
            ac = self.live.aircraft.get(hex_)
            if ac is None or not pts:
                return
            if history.merge(ac, pts, TRAIL_MAX):
                self.map.update()

        history.fetch(hex_, got, self.fetcher.opensky)

    def _on_map_click(self, hex_):
        if self._drawer:  # 좁은 창: 지도를 누르면 목록 서랍 닫기
            self._drawer = False
            self._apply_layout()
        self.select(hex_)

    def _on_table_select(self, *_):
        if self._syncing_selection:
            return
        idxs = self.table.selectionModel().selectedIndexes()
        if idxs:
            self.select(idxs[0].data(Qt.ItemDataRole.UserRole + 1))

    def _center_selected(self, follow=False):
        ac = self.store.aircraft.get(self.map.selected) if self.map.selected else None
        if not ac:
            return
        self.map.center_on(ac.lat, ac.lon, max(self.map.zoom, 7.0))
        if follow:
            self._set_follow(True)

    def _set_follow(self, on):
        on = bool(on) and self.map.selected is not None
        self.follow = on
        if self.cb_follow.isChecked() != on:
            self.cb_follow.blockSignals(True)
            self.cb_follow.setChecked(on)
            self.cb_follow.blockSignals(False)
        self.detail.set_following(on)
        if on:
            self._center_selected()

    def _on_follow_button(self):
        if self.follow:
            self._set_follow(False)
        else:
            self._center_selected(follow=True)

    # ---------- 검색 ----------
    def _on_search_text(self, t):
        self._touch()
        self.map.filter_text = t.strip().upper()
        self.map.update()
        self._refresh_table()

    def _on_search_enter(self):
        t = self.search.text().strip().upper().replace(" ", "")
        if not t:
            return
        cands = [a for a in self.store.aircraft.values()
                 if t in (a.flight.upper(), a.reg.upper().replace("-", ""), a.reg.upper(), a.hex.upper())]
        if not cands:
            cands = [a for a in self.store.aircraft.values() if self.map.passes_filter(a)]
        if cands:
            self._jump_to(cands[0].hex)
            return
        # 지금 화면에 없으면 전 세계에서 편명 → 등록번호 → ICAO 코드 순서로 찾기
        # adsb.fi 먼저 (adsb.lol 은 하루 호출 한도가 작아서 예비)
        self.status_src.setText(f"'{t}' 전 세계에서 찾는 중…")
        fi = "https://opendata.adsb.fi/api/v2"
        lol = "https://api.adsb.lol/v2"
        urls = [("adsb.fi", f"{fi}/callsign/{t}"), ("adsb.fi", f"{fi}/registration/{t}")]
        if len(t) == 6 and all(ch in "0123456789ABCDEF" for ch in t):
            urls.append(("adsb.fi", f"{fi}/hex/{t.lower()}"))
        if self.fetcher.cooldown.get("adsb.lol", 0) < time.time():
            urls += [("adsb.lol", f"{lol}/callsign/{t}"), ("adsb.lol", f"{lol}/reg/{t}")]
        self._global_search(t, urls)

    def _global_search(self, t, urls):
        if not urls:
            self.status_src.setText(f"'{t}' 지금 비행 중인 비행기를 찾지 못했어요")
            return
        src, url = urls[0]

        def done(status, data, err):
            items = []
            if status == 200:
                try:
                    items = parse_readsb(data)
                except Exception:
                    items = []
            if items:
                if self.replay is not None:
                    self._stop_replay()  # 지금 나는 비행기를 찾은 것 → 실시간으로
                self.live.ingest(items, src)
                self._jump_to(items[0]["hex"])
                self.status_src.setText(f"'{t}' 찾음")
            else:
                # adsb.fi 초당 1회 제한 → 다음 요청은 살짝 띄워서
                QTimer.singleShot(1200, lambda: self._global_search(t, urls[1:]))

        Net.instance().get(url, done, timeout_ms=25000)

    def _jump_to(self, hex_):
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.map.filter_text = ""
        self.select(hex_)
        self._center_selected(follow=True)

    # ---------- 필터, 항적, 기록 ----------
    # ---------- 고급 필터 (보기 → 필터) ----------
    def _build_filter_menu(self, fm):
        try:
            f = json.loads(self.qs.value("adv_filter", "") or "{}")
        except (TypeError, ValueError):
            f = {}
        self.map.adv_filter = f if isinstance(f, dict) else {}
        self.act_hide_ground = fm.addAction("지상 비행기 숨기기")
        self.act_hide_ground.setCheckable(True)
        self.act_hide_ground.setChecked(bool(self.map.adv_filter.get("hide_ground")))
        self.act_hide_ground.toggled.connect(lambda on: self._set_filter("hide_ground", on))
        fm.addSeparator()
        grp = QActionGroup(self)
        self._alt_acts = {}
        for key, name in (("", "고도: 전체"), ("low", "고도: 1만 ft 아래"), ("mid", "고도: 1만 ~ 3만 ft"),
                          ("high", "고도: 3만 ft 이상")):
            a = fm.addAction(name)
            a.setCheckable(True)
            a.setChecked((self.map.adv_filter.get("alt") or "") == key)
            grp.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self._set_filter("alt", k))
            self._alt_acts[key] = a
        fm.addSeparator()
        fm.addAction("편명/기종 앞글자로 거르기…", self._ask_prefixes)
        a = fm.addAction("필터 모두 끄기", self._clear_filters)
        a.setShortcut(QKeySequence("Ctrl+Shift+F"))

    def _ask_prefixes(self):
        cur = ", ".join(self.map.adv_filter.get("prefixes") or [])
        text, ok = QInputDialog.getText(self, "편명/기종 앞글자로 거르기",
                                        "쉼표로 여러 개 (예: KAL, AAR, B77, A35). 비우면 끔", text=cur)
        if ok:
            pre = [p.strip().upper() for p in text.replace(" ", ",").split(",") if p.strip()]
            self._set_filter("prefixes", pre)

    def _clear_filters(self):
        self.map.adv_filter = {}
        self.act_hide_ground.setChecked(False)
        self._alt_acts[""].setChecked(True)
        self._set_filter("alt", "")

    def _set_filter(self, key, val):
        self.map.adv_filter[key] = val
        self.qs.setValue("adv_filter", json.dumps(self.map.adv_filter))
        self.map.update()
        self._refresh_table()

    def _on_mil(self, on):
        self.map.military_only = on
        self.map.update()
        self._refresh_table()
        self.fetch_now(force=True)

    def _on_trails(self, on):
        self.map.show_all_trails = on
        self.map.update()

    def _on_record(self, on):
        if on:
            try:
                self.recorder = Recorder(os.path.join(self.data_dir, "records.sqlite"))
            except Exception as e:
                QMessageBox.warning(self, "기록 저장", f"기록 파일을 열지 못했어요: {e}")
                self.cb_record.setChecked(False)
                return
        elif self.recorder:
            self.recorder.close()
            self.recorder = None
        self._refresh_table()

    def _export(self, table):
        path = os.path.join(self.data_dir, "records.sqlite")
        if not os.path.exists(path):
            QMessageBox.information(self, "내보내기", "아직 기록이 없어요. 위쪽 '기록 저장'을 켜 주세요.")
            return
        name = "본비행기" if table == "sightings" else "위치기록"
        out, _ = QFileDialog.getSaveFileName(self, "CSV로 저장",
                                             os.path.join(os.path.expanduser("~"),
                                                          f"{name}_{time.strftime('%Y%m%d_%H%M')}.csv"),
                                             "CSV (*.csv)")
        if not out:
            return
        rec = self.recorder or Recorder(path)
        try:
            n = rec.export_csv(table, out)
        finally:
            if rec is not self.recorder:
                rec.close()
        QMessageBox.information(self, "내보내기", f"{n:,}줄 저장했어요.\n{out}")

    def _open_data_dir(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.data_dir))

    # ---------- 기록 재생 ----------
    def _start_replay(self):
        path = os.path.join(self.data_dir, "records.sqlite")
        sessions = []
        if os.path.exists(path):
            try:
                sessions = ReplayStore.sessions(path)
            except Exception as e:
                QMessageBox.warning(self, "기록 재생", f"기록 파일을 읽지 못했어요: {e}")
                return
        if not sessions:
            QMessageBox.information(
                self, "기록 재생",
                "재생할 위치 기록이 없어요.\n\n파일 → 기록(Ctrl+R)을 켜 두면 보이는 비행기 위치가 저장되고, "
                "다음부터 여기서 다시 볼 수 있어요.\n(설정의 '기록할 때 위치(경로)까지 저장'이 켜져 있어야 해요)")
            return
        sessions = sessions[::-1]  # 최근 것 먼저
        s = sessions[0]
        if len(sessions) > 1:
            names = [describe_session(x) for x in sessions]
            name, ok = QInputDialog.getItem(self, "기록 재생", "어느 기록을 볼까요?", names, 0, False)
            if not ok:
                return
            s = sessions[names.index(name)]
        rs = ReplayStore(self)
        try:
            n = rs.load(path, s[0] - 1, s[1] + 1)
        except Exception as e:
            QMessageBox.warning(self, "기록 재생", f"기록을 불러오지 못했어요: {e}")
            return
        if not n:
            return
        if self.replay is not None:
            self._stop_replay(fetch=False)
        self.select(None)
        self.replay = rs
        self.store = rs
        self.map.store = rs
        rs.updated.connect(self._on_store_updated)
        # 기록된 곳으로 지도 옮기기 (첫 위치들의 가운데값)
        firsts = [pts[0] for _, pts in rs.tracks.values()]
        w, h = self.map.width(), self.map.height()

        def on_screen(p):
            x, y = self.map.lonlat_to_screen(p[2], p[1])
            return 0 <= x <= w and 0 <= y <= h

        if not any(on_screen(p) for p in firsts):
            lats = sorted(p[1] for p in firsts)
            lons = sorted(p[2] for p in firsts)
            self.map.center_lat, self.map.center_lon = lats[len(lats) // 2], lons[len(lons) // 2]
        self.replay_bar.set_range(rs.t0, rs.t1)
        self.replay_bar.show()
        self.status_src.setText(f"기록 재생 중: {describe_session(s)}  |  실시간 데이터 받기 멈춤")
        self.map.update()

    def _replay_seek(self, t: float):
        rs = self.replay
        if rs is None:
            return
        rs.set_time(t, force=not self.replay_bar.timer.isActive())
        self.replay_bar.set_count(len(rs.aircraft))
        if self.follow and self.map.selected:
            ac = rs.aircraft.get(self.map.selected)
            if ac:
                self.map.center_lat, self.map.center_lon = ac.lat, ac.lon
        self.map.update()

    def _stop_replay(self, fetch=True):
        rs = self.replay
        if rs is None:
            return
        self.replay_bar.stop()
        self.replay_bar.hide()
        try:
            rs.updated.disconnect(self._on_store_updated)
        except (RuntimeError, TypeError):
            pass
        self.replay = None
        self.store = self.live
        self.map.store = self.live
        self.select(None)
        rs.deleteLater()
        self.live.advance()
        self._refresh_table()
        self.status_src.setText("실시간으로 돌아왔어요")
        self.map.update()
        if fetch:
            self.fetch_now(force=True)

    # ---------- 비상 ----------
    def _mute_emergencies(self):
        """배너의 '30분 무시': 지금 비상인 비행기들을 (hex, 스쿼크) 단위로 30분 동안 다시 안 알림."""
        until = time.time() + 30 * 60
        for h, _, _ in self._emergencies:
            ac = self.live.aircraft.get(h)
            if ac:
                self._muted[(h, ac.squawk)] = until
        self._emergencies = []
        self.banner.hide()

    def _on_emergency(self, ac):
        now = time.time()
        self._muted = {k: t for k, t in self._muted.items() if t > now}
        if (ac.hex, ac.squawk) in self._muted:
            return  # 무시 중. 스쿼크가 바뀌면(예: 7600 → 7700) 키가 달라서 다시 알림
        txt = ac.emergency_text()
        self._emergencies = [e for e in self._emergencies if e[0] != ac.hex] + [(ac.hex, ac.label, txt)]
        live = [e for e in self._emergencies if e[0] in self.live.aircraft]
        self._emergencies = live
        more = f"   외 {len(live) - 1}대" if len(live) > 1 else ""
        self.banner.set_message(f"비상 신호  {ac.squawk}", f"{ac.label}  ·  {txt}{more}")
        self.banner.show()
        self.banner.raise_()
        self.map._place_overlays()
        if self.cfg["sound"]:
            QApplication.beep()
        if self.tray:
            self.tray.showMessage("비상 스쿼크", f"{ac.label}: {txt}", QSystemTrayIcon.MessageIcon.Warning, 8000)

    def _scan_emergency(self):
        if not self.cfg["emergency_watch"] or self._sqk_busy:
            return
        sq = WATCH_SQUAWKS[self._sqk_i % len(WATCH_SQUAWKS)]
        self._sqk_i += 1
        self._sqk_busy = True

        def done(items, note):
            self._sqk_busy = False
            if items is None:
                return
            self._sqk_ok = time.time()
            items = [it for it in items if it.get("squawk") == sq]
            if items:
                # 화면 밖 비행기도 넣어 둠 → 배너를 누르면 바로 그 비행기로. 계속 안 오면 '신호 끊김' 시간 뒤 지워짐
                self.live.ingest(items, "adsb.fi (전 세계 비상 감시)")

        self.fetcher.squawk_scan(sq, done)

    def _watch_text(self) -> str:
        if not self.cfg["emergency_watch"]:
            return ""
        if self._sqk_ok and time.time() - self._sqk_ok < SQK_STEP * len(WATCH_SQUAWKS) * 3:
            return "  ·  전 세계 비상 감시 중"
        return "  ·  전 세계 비상 감시 연결 안 됨" if self._sqk_i > len(WATCH_SQUAWKS) else ""

    def _show_emergency(self):
        live = [e for e in self._emergencies if e[0] in self.live.aircraft]
        if live:
            if self.replay is not None:
                self._stop_replay()
            self._jump_to(live[-1][0])
        else:
            self.banner.hide()

    # ---------- 기타 ----------
    def _set_korean_names(self, on: bool):
        """노선 도시 이름 한국어/영어. 인스펙터 링크, 보기 메뉴, 설정 어디서 바꿔도 같이 맞춤."""
        on = bool(on)
        self.cfg["korean_names"] = on
        self.qs.setValue("korean_names", on)
        self.detail.set_korean_names(on)
        act = getattr(self, "act_korean", None)
        if act is not None and act.isChecked() != on:
            act.setChecked(on)

    def _apply_motion(self):
        """설정값으로 움직임 방식과 지연 시간을 정함. B 는 새로고침 간격 + 3초 (다음 위치가 올 때까지 기다림)."""
        mode = self.cfg["motion_mode"]
        if mode == "a":
            delay = 0.0
        elif mode == "b":
            delay = max(3, self.cfg["refresh"]) + B_EXTRA_DELAY
        else:
            delay = max(0.5, self.cfg["motion_delay_ms"] / 1000)
        self.live.set_motion(mode, delay)
        self.map.update()

    def _set_motion_mode(self, mode: str):
        self.cfg["motion_mode"] = mode
        self.qs.setValue("motion_mode", mode)
        self._apply_motion()
        a = self.act_motion.get(mode)
        if a is not None and not a.isChecked():
            a.setChecked(True)

    def _set_motion_debug(self, on: bool):
        self.cfg["motion_debug"] = bool(on)
        self.qs.setValue("motion_debug", bool(on))
        self.map.show_motion_debug = bool(on)
        self.map.update()

    def _export_motion(self):
        if not self.live.events:
            QMessageBox.information(self, "움직임 분석", "아직 모은 기록이 없어요. 비행기가 몇 번 업데이트된 뒤에 다시 해 주세요.")
            return
        out, _ = QFileDialog.getSaveFileName(self, "움직임 분석 CSV로 저장",
                                             os.path.join(os.path.expanduser("~"),
                                                          f"움직임분석_{time.strftime('%Y%m%d_%H%M')}.csv"),
                                             "CSV (*.csv)")
        if not out:
            return
        ne, ns = self.live.export_motion(out)
        base, ext = os.path.splitext(out)
        QMessageBox.information(self, "움직임 분석",
                                f"새 위치 {ne:,}줄, 화면 속도 {ns:,}줄 저장했어요.\n{out}\n{base}_speed{ext or '.csv'}")

    def _open_settings(self):
        d = SettingsDialog(self.cfg, self)
        style_titlebar(d)
        if d.exec():
            scale_keys = ("font_family", "font_size", "scale_frame", "scale_content", "scale_map", "auto_grow")
            old_font = tuple(self.cfg[k] for k in scale_keys)
            old_theme = self.cfg["theme"]
            self.cfg.update(d.values())
            for k, v in self.cfg.items():
                self.qs.setValue(k, v)
            self._touch()
            self.live.stale_sec = self.cfg["stale"]
            self.tiles.set_style(self.cfg["tile_style"], self.cfg["custom_tiles"])
            self.map.show_labels = self.cfg["labels"]
            self._set_korean_names(bool(self.cfg["korean_names"]))
            self._set_motion_mode(self.cfg["motion_mode"])
            self.lookup.planespotters_contact = self.cfg["ps_contact"]
            self.lookup._photo.clear()
            self.fetcher.opensky.set_credentials(self.cfg["os_client_id"], self.cfg["os_client_secret"])
            if tuple(self.cfg[k] for k in scale_keys) != old_font:
                apply_font(QApplication.instance(), self.cfg["font_family"], self.cfg["font_size"])
                apply_scales(self.cfg)
                theme.refresh()  # 글자 크기 단계를 새 글꼴 크기에 맞춰 다시 만듦
                self._tier = None  # 패널 너비도 다시
                self._apply_layout()
                self.detail.update_fonts()
                self._relayout_list()
                self._refresh_table()
            if self.cfg["theme"] != old_theme:
                theme.set_mode(self.cfg["theme"])
            self.map.update()

    def _about(self):
        QMessageBox.about(self, "정보",
                          "ADS-B 비행 추적기\n\n"
                          "비행 데이터: adsb.lol, adsb.fi (ODbL), OpenSky Network\n"
                          "기체 등록 정보: adsbdb.com\n"
                          "노선, 공항, 항공사: vradarserver standing-data (CC0)\n사진: planespotters.net, airport-data.com\n"
                          "지도: © OpenStreetMap contributors\n"
                          "날씨 레이더: RainViewer (rainviewer.com, 개인용 무료 API)\n"
                          "글꼴: Pretendard (SIL Open Font License)\n\n"
                          "노선 정보는 편명 데이터베이스 기준 예상값이라 실제와 다를 수 있어요.")

    # ---------- 관심 목록 (보기 → 관심 목록) ----------
    def _ask_watchlist(self):
        cur = ", ".join(self.watcher.patterns)
        text, ok = QInputDialog.getText(
            self, "관심 목록",
            "나타나면 알려 줄 편명, 등록번호, 기종, ICAO 코드 (쉼표로 여러 개, * ? 가능)\n"
            "예: KAL0*, HL8*, A388, B74*.   비우면 끔. 같은 비행기는 30분에 한 번만 알림", text=cur)
        if ok:
            self.watcher.patterns = watch.parse(text)
            self.qs.setValue("watchlist", ", ".join(self.watcher.patterns))
            self._check_watch()

    def _check_watch(self):
        hits = self.watcher.check(self.store.aircraft.values())
        if not hits:
            return
        names = ", ".join(f"{ac.label} ({p})" for ac, p in hits[:3]) + (f" 외 {len(hits) - 3}대" if len(hits) > 3 else "")
        self.status_src.setText(f"{time.strftime('%H:%M:%S')}  관심 비행기: {names}")
        if self.tray:
            self.tray.showMessage("관심 비행기 나타남", names, QSystemTrayIcon.MessageIcon.Information, 6000)

    def _airline_name(self, code):
        sd = getattr(self.lookup, "sd", None)
        a = sd.airline(code + "1") if sd else None  # 캐시에 있을 때만 (없으면 받아 두고 다음 새로고침에 표시)
        return a["name"] if a else None

    def _show_stats(self):
        from .stats import StatsDialog
        if getattr(self, "_stats_dlg", None) is None:
            self._stats_dlg = StatsDialog(
                lambda: [a for a in self.store.aircraft.values() if self.map.passes_filter(a)],
                self._airline_name, self)
        self._stats_dlg.refresh()
        self._stats_dlg.show()
        self._stats_dlg.raise_()

    def _set_airports(self, on):
        self.cfg["airports"] = bool(on)
        self.qs.setValue("airports", bool(on))
        self.map.show_airports = bool(on)
        self.map.update()

    def _set_weather(self, on):
        """날씨 레이더 (RainViewer, 키 없음, 개인용 무료). 켜 있을 때만 10분마다 목록을 받음."""
        self.cfg["weather"] = bool(on)
        self.qs.setValue("weather", bool(on))
        self.weather.set_enabled(bool(on))

    def _on_home(self, h):
        """지도 우클릭으로 내 위치를 정하거나 지움 → 저장, 목록 거리 표시."""
        self.qs.setValue("home", f"{h[0]:.5f},{h[1]:.5f}" if h else "")
        table_mod.HOME[0] = h

    def _save_view(self):
        self.qs.setValue("zoom", self.map.zoom)
        self.qs.setValue("lat", self.map.center_lat)
        self.qs.setValue("lon", self.map.center_lon)

    def closeEvent(self, e):
        # 창 닫으면 무조건 프로그램 끝. 중간 정리에서 오류가 나도 끝내기는 꼭 함
        # (창 모드 exe 는 오류가 안 보여서, 예전엔 창만 사라지고 프로세스가 남을 수 있었음)
        steps = (self._save_view,
                 lambda: self.qs.setValue("geometry", self.saveGeometry()),
                 self.qs.sync,
                 lambda: [t.stop() for t in (self.refresh_timer, self.anim_timer, self.view_timer)],
                 lambda: self.recorder and self.recorder.close(),
                 lambda: self.tray and self.tray.hide(),
                 lambda: Net.instance().shutdown())  # 열린 연결 정리
        for step in steps:
            try:
                step()
            except Exception:
                pass
        self.recorder = None
        e.accept()
        QApplication.instance().quit()
        # 그래도 3초 안에 안 끝나면 강제로 끝냄
        QTimer.singleShot(3000, lambda: os._exit(0))
