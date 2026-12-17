"""설정 창 (macOS 시스템 설정 스타일: 섹션 제목 + 둥근 묶음 상자, 줄마다 왼쪽 이름 / 오른쪽 컨트롤)."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QFontComboBox, QFrame, QHBoxLayout, QLineEdit,
                               QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .fonts import DEFAULT_BODY_PX, DEFAULT_FAMILY
from .sources import OpenSkyAuth
from .store import MOTION_MODES
from .tiles import TILE_STYLES
from .widgets import Card, Segmented, Switch, label

THEMES = [("system", "시스템"), ("light", "라이트"), ("dark", "다크")]


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("Settings")
        self.setWindowTitle("ADS-B 비행 추적기 설정")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.resize(560, 680)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        pane = QWidget()
        pane.setObjectName("Pane")
        self._lay = QVBoxLayout(pane)
        self._lay.setContentsMargins(20, 16, 20, 20)
        self._lay.setSpacing(0)
        scroll.setWidget(pane)
        outer.addWidget(scroll, 1)

        # ----- 모양 -----
        c = self._section("모양")
        self.theme = Segmented([t[1] for t in THEMES],
                               next((i for i, t in enumerate(THEMES) if t[0] == cfg.get("theme")), 0))
        c.add_row("화면 모드", self.theme)
        self.font_family = QFontComboBox()
        self.font_family.setCurrentFont(QFont(cfg["font_family"] or DEFAULT_FAMILY))
        self.font_family.setMaximumWidth(220)
        c.add_row("글꼴", self.font_family)
        # 글자 크기: 구역마다 따로 (%)
        self.font_size_old = int(cfg.get("font_size", 0) or 0)  # 예전 버전의 pt 설정 (기본값 누르면 지움)
        self.scales = {}
        for key, name in (("scale_frame", "메뉴, 버튼 글자"), ("scale_content", "목록, 상세 글자"),
                          ("scale_map", "지도 이름표 글자")):
            sp = QSpinBox()
            sp.setRange(70, 200)
            sp.setSingleStep(5)
            sp.setSuffix(" %")
            sp.setValue(int(cfg.get(key, 100) or 100))
            sp.setMinimumWidth(self.fontMetrics().horizontalAdvance("200 %") + 44)
            self.scales[key] = sp
            if key == "scale_frame":
                row = QWidget()
                sl = QHBoxLayout(row)
                sl.setContentsMargins(0, 0, 0, 0)
                sl.setSpacing(8)
                reset = QPushButton("기본값")
                reset.setAutoDefault(False)
                reset.clicked.connect(self._reset_font)
                sl.addWidget(sp)
                sl.addWidget(reset)
                c.add_row(name, row)
            else:
                c.add_row(name, sp)
        self.auto_grow = Switch(bool(cfg.get("auto_grow", True)))
        c.add_row("창이 넓으면 목록, 상세 글자 키우기", self.auto_grow)
        self._note(f"기본 글꼴은 Pretendard, 본문은 {DEFAULT_BODY_PX}픽셀이에요. 글자 크기는 네 단계(12, 14, 19, 26픽셀)만 써요. "
                   "메뉴와 버튼은 거의 고정이고, 목록과 상세는 창 가로가 1400에서 2560으로 넓어지면 최대 15% 커져요.")

        # ----- 지도 -----
        c = self._section("지도")
        self.style = QComboBox()
        for k, v in TILE_STYLES.items():
            self.style.addItem(v[0], k)
        self.style.setCurrentIndex(max(0, self.style.findData(cfg["tile_style"])))
        c.add_row("지도 스타일", self.style)
        self.labels = Switch(cfg["labels"])
        c.add_row("확대했을 때 편명 표시", self.labels)
        self.korean_names = Switch(cfg["korean_names"])
        c.add_row("노선 도시 이름 한국어로", self.korean_names)
        self.custom = QLineEdit(cfg["custom_tiles"])
        self.custom.setPlaceholderText("https://타일서버/{z}/{x}/{y}.png?key=내키")
        self.custom.setMinimumWidth(260)
        c.add_row("사용자 지정 타일 URL", self.custom)
        self.style.currentIndexChanged.connect(self._sync_custom)
        self._sync_custom()
        self._note("MapTiler, Stadia, Thunderforest 같은 곳에서 무료 키를 받으면 다른 지도도 쓸 수 있어요. "
                   "지도 스타일을 '사용자 지정 URL'로 고르고 {z} {x} {y} 가 들어간 주소를 넣으세요.")

        # ----- 데이터 -----
        c = self._section("데이터")
        self.refresh = QSpinBox()
        self.refresh.setRange(3, 120)
        self.refresh.setSuffix(" 초")
        self.refresh.setValue(cfg["refresh"])
        c.add_row("새로고침 간격", self.refresh)
        self.idle = QComboBox()
        self._idle_values = [0, 5, 15, 30, 60]
        for v in self._idle_values:
            self.idle.addItem("멈추지 않음" if v == 0 else f"{v}분 뒤")
        cur = cfg.get("idle_pause", 15)
        self.idle.setCurrentIndex(self._idle_values.index(cur) if cur in self._idle_values else 2)
        c.add_row("조작이 없으면 업데이트 멈춤", self.idle)
        self.stale = QSpinBox()
        self.stale.setRange(20, 600)
        self.stale.setSuffix(" 초")
        self.stale.setValue(cfg["stale"])
        c.add_row("신호가 끊긴 비행기 지우기", self.stale)
        self._note("무료 API는 호출 한도가 있어요 (adsb.fi 초당 1회, adsb.lol 하루 500회). "
                   "그래서 새로고침 사이에는 속도와 방향으로 위치를 추정해 비행기를 움직이고, "
                   "다른 창을 보고 있으면 30초마다, 창을 내리면 아예 멈춰요.")

        # ----- 움직임 -----
        c = self._section("비행기 움직임")
        self.motion = QComboBox()
        self._motion_keys = list(MOTION_MODES)
        for k in self._motion_keys:
            self.motion.addItem(MOTION_MODES[k], k)
        self.motion.setCurrentIndex(max(0, self.motion.findData(cfg.get("motion_mode", "b"))))
        c.add_row("움직임 방식", self.motion)
        self.motion_delay = QDoubleSpinBox()
        self.motion_delay.setRange(0.5, 10.0)
        self.motion_delay.setSingleStep(0.5)
        self.motion_delay.setDecimals(1)
        self.motion_delay.setSuffix(" 초")
        self.motion_delay.setValue(cfg.get("motion_delay_ms", 2000) / 1000)
        c.add_row("C 방식 지연", self.motion_delay)
        self.motion.currentIndexChanged.connect(
            lambda: self.motion_delay.setEnabled(self.motion.currentData() == "c"))
        self.motion_delay.setEnabled(self.motion.currentData() == "c")
        self._note("A: 지금 위치를 속도와 방향으로 추정해요 (가장 실시간, 위치가 올 때 살짝 보정). "
                   "B: 새로고침 간격 + 3초만큼 늦게 보여 주고, 받은 위치 사이를 이어요 (가장 매끄럽지만 늦음). "
                   "C: 조금만 늦게 보여 주고 모자란 만큼 추정해요. "
                   "보기 → 움직임 분석을 켜면 방식별 오차와 화면 속도 출렁임을 볼 수 있어요.")

        # ----- OpenSky 계정 -----
        c = self._section("OpenSky 계정 (선택)")
        self.os_id = QLineEdit(cfg.get("os_client_id", ""))
        self.os_id.setPlaceholderText("client_id")
        self.os_id.setMinimumWidth(260)
        c.add_row("Client ID", self.os_id)
        self.os_secret = QLineEdit(cfg.get("os_client_secret", ""))
        self.os_secret.setPlaceholderText("client_secret")
        self.os_secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.os_secret.setMinimumWidth(260)
        c.add_row("Client Secret", self.os_secret)
        test_row = QWidget()
        tl = QHBoxLayout(test_row)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(8)
        self.os_result = label("", role="subheadline", tone="secondary")
        self.os_test = QPushButton("연결 확인")
        self.os_test.setAutoDefault(False)
        self.os_test.clicked.connect(self._test_opensky)
        tl.addWidget(self.os_result, 1)
        tl.addWidget(self.os_test)
        c.add_row("로그인", test_row)
        self._note("계정이 없으면 익명으로 써요 (하루 400크레딧, 전 세계 화면은 2분마다). "
                   "opensky-network.org 에 무료로 가입한 뒤 Account 페이지에서 API Client 를 만들면 "
                   "client_id 와 secret 을 받을 수 있어요. 넣으면 하루 4000크레딧이 돼서 전 세계 화면을 30초마다 "
                   "새로 받아요. 값은 이 컴퓨터의 앱 설정에만 저장돼요.")

        # ----- 알림 및 기록 -----
        c = self._section("알림 및 기록")
        self.watch = Switch(cfg.get("emergency_watch", True))
        c.add_row("전 세계 비상 스쿼크 감시", self.watch)
        self.sound = Switch(cfg["sound"])
        c.add_row("비상 스쿼크 알림 소리", self.sound)
        self.positions = Switch(cfg["record_positions"])
        c.add_row("기록할 때 위치(경로)까지 저장", self.positions)
        self._note("전 세계 감시는 지금 보는 지역과 상관없이 7700(비상), 7600(무선 고장), 7500(납치)을 "
                   "각각 15초마다 확인해요 (adsb.fi, 5초마다 1번). 창을 내려도 계속 확인하고 알림을 띄워요. "
                   "위치까지 저장하면 넓은 화면에서는 기록 파일이 빨리 커져요.")

        # ----- 사진 -----
        c = self._section("사진")
        self.contact = QLineEdit(cfg["ps_contact"])
        self.contact.setPlaceholderText("https://github.com/내아이디 또는 이메일")
        self.contact.setMinimumWidth(260)
        c.add_row("planespotters 연락처", self.contact)
        self._note("planespotters.net 사진 API는 요청에 연락처(URL이나 이메일)를 넣어야 응답해요. "
                   "비워 두면 다른 무료 사진 소스만 써서 사진이 없는 비행기가 많아져요.")
        self._lay.addStretch(1)

        # ----- 아래 버튼 -----
        bar = QWidget()
        bar.setObjectName("SettingsBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(20, 12, 20, 14)
        bl.setSpacing(8)
        bl.addStretch(1)
        cancel = QPushButton("취소")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        ok = QPushButton("확인")
        ok.setDefault(True)
        ok.setProperty("primary", True)
        ok.clicked.connect(self.accept)
        for b in (cancel, ok):
            b.setMinimumWidth(84)
            bl.addWidget(b)
        sep = QFrame()
        sep.setObjectName("RowSep")
        sep.setFixedHeight(1)
        outer.addWidget(sep)
        outer.addWidget(bar)

    def _section(self, title) -> Card:
        if self._lay.count():
            self._lay.addSpacing(20)
        h = label(title, weight="semibold")
        h.setContentsMargins(10, 0, 0, 0)
        self._lay.addWidget(h)
        self._lay.addSpacing(6)
        card = Card()
        self._lay.addWidget(card)
        return card

    def _note(self, text):
        self._lay.addSpacing(6)
        n = label(text, role="subheadline", tone="secondary", wrap=True)
        n.setContentsMargins(10, 0, 10, 0)
        self._lay.addWidget(n)

    def _sync_custom(self):
        self.custom.setEnabled(self.style.currentData() == "custom")

    def _test_opensky(self):
        cid, secret = self.os_id.text().strip(), self.os_secret.text().strip()
        if not cid or not secret:
            self.os_result.setText("둘 다 넣어 주세요")
            return
        self.os_test.setEnabled(False)
        self.os_result.setText("확인 중…")
        auth = OpenSkyAuth()
        auth.set_credentials(cid, secret)
        self._auth = auth  # 응답 올 때까지 살려 둠

        def done(ok, msg):
            try:
                self.os_test.setEnabled(True)
                self.os_result.setText("로그인 성공 (하루 4000크레딧)" if ok else msg)
            except RuntimeError:
                pass  # 그 사이 창이 닫힘

        auth.request_token(done)

    def _reset_font(self):
        self.font_family.setCurrentFont(QFont(DEFAULT_FAMILY))
        for sp in self.scales.values():
            sp.setValue(100)
        self.auto_grow.setChecked(True)
        self.font_size_old = 0

    def values(self) -> dict:
        return {
            "theme": THEMES[self.theme.currentIndex()][0],
            "font_family": self.font_family.currentFont().family(),
            "font_size": self.font_size_old,
            **{k: sp.value() for k, sp in self.scales.items()},
            "auto_grow": self.auto_grow.isChecked(),
            "refresh": self.refresh.value(),
            "idle_pause": self._idle_values[self.idle.currentIndex()],
            "stale": self.stale.value(),
            "tile_style": self.style.currentData(),
            "custom_tiles": self.custom.text().strip(),
            "labels": self.labels.isChecked(),
            "korean_names": self.korean_names.isChecked(),
            "motion_mode": self.motion.currentData(),
            "motion_delay_ms": int(round(self.motion_delay.value() * 1000)),
            "sound": self.sound.isChecked(),
            "emergency_watch": self.watch.isChecked(),
            "record_positions": self.positions.isChecked(),
            "ps_contact": self.contact.text().strip(),
            "os_client_id": self.os_id.text().strip(),
            "os_client_secret": self.os_secret.text().strip(),
        }
