"""Apple Human Interface Guidelines(macOS) 기준 색, 글자 크기, 스타일시트.

- 색: macOS 시맨틱 컬러와 시스템 컬러 값을 참고해서 직접 만든 팔레트 (라이트/다크).
- 글자: macOS 텍스트 스타일(Body 13 기준) 비율. 글꼴은 Pretendard(설정에서 변경 가능).
- 모드: 시스템 따라가기 / 라이트 / 다크.
"""
import os
import sys

from PySide6.QtCore import QObject, QStandardPaths, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from . import icons


def rgba(hex_: str, a: float = 1.0) -> QColor:
    c = QColor(hex_)
    c.setAlphaF(a)
    return c


LIGHT = {
    "dark": False,
    # 배경
    "toolbar": rgba("#F6F6F6"),          # 제목 막대 + 도구 막대 (통합 도구 막대)
    "window": rgba("#ECECEC"),
    "sidebar": rgba("#EBEBEB"),          # 사이드바 (반투명 재질 대신 불투명 근사값)
    "content": rgba("#FFFFFF"),          # 인스펙터, 목록 바탕
    "card": rgba("#000000", 0.035),      # 묶음 상자 (System Settings 스타일)
    "card_border": rgba("#000000", 0.06),
    "divider": rgba("#D4D4D4"),          # 분할 영역 사이 선
    "separator": rgba("#000000", 0.10),
    # 글자
    "label": rgba("#000000", 0.85),
    "label2": rgba("#000000", 0.50),
    "label3": rgba("#000000", 0.26),
    "label4": rgba("#000000", 0.10),
    # 채우기
    "fill": rgba("#000000", 0.06),
    "fill2": rgba("#000000", 0.10),
    "fill3": rgba("#000000", 0.16),
    "control": rgba("#FFFFFF"),
    "control_border": rgba("#000000", 0.14),
    "field": rgba("#FFFFFF"),
    "field_border": rgba("#000000", 0.13),
    "seg_track": rgba("#000000", 0.06),
    "seg_thumb": rgba("#FFFFFF"),
    "switch_off": rgba("#000000", 0.09),
    # 선택
    "accent": rgba("#007AFF"),
    "accent_pressed": rgba("#0062CC"),
    "selection": rgba("#0064E1"),
    "selection_inactive": rgba("#DCDCDC"),
    "on_accent": rgba("#FFFFFF"),
    # 지도 위 재질 (반투명 카드)
    "material": rgba("#FFFFFF", 0.86),
    "material_border": rgba("#000000", 0.08),
    "material_label": rgba("#000000", 0.85),
    "map_bg": rgba("#E9E9E6"),
    "plane_outline": rgba("#FFFFFF", 0.95),
    "shadow": rgba("#000000", 0.16),
    "menu": rgba("#F6F6F6"),
    "tooltip": rgba("#FFFFFF"),
    # 시스템 컬러 (macOS 14/15)
    "red_text": rgba("#D70015"), "orange_text": rgba("#C93400"),  # 밝은 바탕 글자용 (원색은 대비 2~3.5:1)
    "red": rgba("#FF3B30"), "orange": rgba("#FF9500"), "yellow": rgba("#FFCC00"), "green": rgba("#28CD41"),
    "mint": rgba("#00C7BE"), "teal": rgba("#59ADC4"), "cyan": rgba("#55BEF0"), "blue": rgba("#007AFF"),
    "indigo": rgba("#5856D6"), "purple": rgba("#AF52DE"), "pink": rgba("#FF2D55"), "gray": rgba("#8E8E93"),
}

DARK = {
    "dark": True,
    "toolbar": rgba("#2D2D2D"),
    "window": rgba("#323232"),
    "sidebar": rgba("#262626"),
    "content": rgba("#1E1E1E"),
    "card": rgba("#FFFFFF", 0.055),
    "card_border": rgba("#FFFFFF", 0.06),
    "divider": rgba("#0F0F0F"),
    "separator": rgba("#FFFFFF", 0.10),
    "label": rgba("#FFFFFF", 0.85),
    "label2": rgba("#FFFFFF", 0.55),
    "label3": rgba("#FFFFFF", 0.25),
    "label4": rgba("#FFFFFF", 0.10),
    "fill": rgba("#FFFFFF", 0.08),
    "fill2": rgba("#FFFFFF", 0.12),
    "fill3": rgba("#FFFFFF", 0.18),
    "control": rgba("#FFFFFF", 0.16),
    "control_border": rgba("#FFFFFF", 0.06),
    "field": rgba("#FFFFFF", 0.05),
    "field_border": rgba("#FFFFFF", 0.12),
    "seg_track": rgba("#FFFFFF", 0.08),
    "seg_thumb": rgba("#FFFFFF", 0.26),
    "switch_off": rgba("#FFFFFF", 0.14),
    "accent": rgba("#0A84FF"),
    "accent_pressed": rgba("#3D9BFF"),
    "selection": rgba("#0059D1"),
    "selection_inactive": rgba("#464646"),
    "on_accent": rgba("#FFFFFF"),
    "material": rgba("#2A2A2A", 0.84),
    "material_border": rgba("#FFFFFF", 0.10),
    "material_label": rgba("#FFFFFF", 0.88),
    "map_bg": rgba("#1B1D21"),
    "plane_outline": rgba("#000000", 0.75),
    "shadow": rgba("#000000", 0.45),
    "menu": rgba("#2B2B2B"),
    "tooltip": rgba("#3A3A3A"),
    "red_text": rgba("#FF453A"), "orange_text": rgba("#FF9F0A"),
    "red": rgba("#FF453A"), "orange": rgba("#FF9F0A"), "yellow": rgba("#FFD60A"), "green": rgba("#32D74B"),
    "mint": rgba("#63E6E2"), "teal": rgba("#6AC4DC"), "cyan": rgba("#5AC8F5"), "blue": rgba("#0A84FF"),
    "indigo": rgba("#5E5CE6"), "purple": rgba("#BF5AF2"), "pink": rgba("#FF375F"), "gray": rgba("#98989D"),
}

# 글자 단계: 이름 → (본문 14px 기준 크기, 굵기, 자간 %). 크기는 12 / 14 / 19 / 26 네 가지만 씀
# (비슷한 크기 여러 개 대신, 강조는 굵기와 글자 색 3단계로 나눔)
TOKENS = {
    "t1": (26, 700, -2.0),     # 제목1: 상세 맨 위 편명
    "t2": (19, 600, -1.5),     # 제목2: 공항 코드, 큰 숫자
    "t3": (14, 600, 0.0),      # 제목3: 구역 제목
    "body": (14, 400, -0.5),   # 본문
    "num": (14, 500, 0.0),     # 표, 숫자 (숫자 폭 고정)
    "label": (12, 500, 1.5),   # 라벨: 항목 이름 (중간 회색)
    "sub": (12, 400, 0.0),     # 보조: 단위, 시각, 둘째 줄 (연한 회색)
    "code": (12, 500, 0.0),    # 코드: hex, 좌표 (고정폭)
}
# 예전 이름 → 새 단계 (기존 코드가 그대로 돌게)
ALIAS = {"largeTitle": "t1", "title1": "t1", "title2": "t2", "title3": "t2", "headline": "t3",
         "callout": "body", "subheadline": "label", "footnote": "sub", "caption1": "sub", "caption2": "label",
         "caption": "sub"}
TEXT_STYLES = {**{k: TOKENS[v][:2] for k, v in ALIAS.items()}, **{k: v[:2] for k, v in TOKENS.items()}}
BODY_PX = 14
MIN_PX = 11  # 아무리 줄여도 이 아래로는 안 줄임

# 구역 배율 (설정에서 사용자가 곱하는 값과 따로). frame: 메뉴, 도구 막대, 버튼 (거의 고정)
# content: 목록, 상세 (창이 넓으면 자동으로 조금 커짐), map: 지도 위 이름표, 범례
ZONE_BASE = {"frame": 0.93, "content": 1.0, "map": 1.0}
MONO = "Consolas" if sys.platform == "win32" else "Menlo"


def token(style: str) -> str:
    return ALIAS.get(style, style if style in TOKENS else "body")


def css(c: QColor) -> str:
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alphaF():.3f})"


def blend(fg: QColor, bg: QColor) -> QColor:
    """반투명 색을 배경 위에 얹은 불투명 색 (팔레트용)."""
    a = fg.alphaF()
    return QColor(int(fg.red() * a + bg.red() * (1 - a)), int(fg.green() * a + bg.green() * (1 - a)),
                  int(fg.blue() * a + bg.blue() * (1 - a)))


class ThemeManager(QObject):
    changed = Signal()
    fontsChanged = Signal()  # 글자 크기만 바뀜 (창 너비 따라 본문 키움 등)

    def __init__(self):
        super().__init__()
        self.user_scale = {"frame": 1.0, "content": 1.0, "map": 1.0}
        self.auto_grow = True
        self.grow = 1.0
        self.mode = "system"
        self.T = DARK
        self._app = None
        self._busy = False
        self._icon_bindings = []  # (위젯/액션, 아이콘 이름, 켜짐 색 키, 크기)

    # ---------- 상태 ----------
    @property
    def dark(self) -> bool:
        return self.T["dark"]

    def c(self, key: str) -> QColor:
        return QColor(self.T[key])

    # ---------- 시작, 모드 ----------
    def setup(self, app: QApplication, mode: str = "system"):
        self._app = app
        app.setStyle("Fusion")
        try:
            app.styleHints().colorSchemeChanged.connect(self._on_system_scheme)
        except AttributeError:
            pass
        self.set_mode(mode)

    def set_mode(self, mode: str):
        self.mode = mode if mode in ("system", "light", "dark") else "system"
        hints = self._app.styleHints()
        target = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(self.mode, Qt.ColorScheme.Unknown)
        self._busy = True
        try:
            if hasattr(hints, "setColorScheme"):  # Qt 6.8+: 맥/윈도우 기본 창 장식도 같은 모드로
                hints.setColorScheme(target)
        finally:
            self._busy = False
        self.refresh()

    def _system_is_dark(self) -> bool:
        try:
            return self._app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        except AttributeError:
            return True

    def _on_system_scheme(self, *_):
        if self._busy or self.mode != "system":
            return
        if self._system_is_dark() != self.dark:
            self.refresh()

    # ---------- 적용 ----------
    def refresh(self):
        if self.mode == "light":
            dark = False
        elif self.mode == "dark":
            dark = True
        else:
            dark = self._system_is_dark()
        self.T = DARK if dark else LIGHT
        app = self._app
        app.setPalette(self._palette())
        app.setStyleSheet(self._qss())
        for w in app.topLevelWidgets():
            if w.isWindow() and w.isVisible():
                style_titlebar(w)
        self._refresh_icons()
        self.changed.emit()

    def _palette(self) -> QPalette:
        T = self.T
        p = QPalette()
        R, G = QPalette.ColorRole, QPalette.ColorGroup
        win, base = T["window"], T["content"]
        label = blend(T["label"], base)
        p.setColor(R.Window, win)
        p.setColor(R.WindowText, blend(T["label"], win))
        p.setColor(R.Base, base)
        p.setColor(R.AlternateBase, blend(T["fill"], base))
        p.setColor(R.Text, label)
        p.setColor(R.Button, blend(T["control"], win))
        p.setColor(R.ButtonText, blend(T["label"], win))
        p.setColor(R.Highlight, T["selection"])
        p.setColor(R.HighlightedText, T["on_accent"])
        p.setColor(R.PlaceholderText, blend(T["label3"], base))
        p.setColor(R.ToolTipBase, T["tooltip"])
        p.setColor(R.ToolTipText, label)
        p.setColor(R.Link, T["accent"])
        p.setColor(R.Accent, T["accent"])
        p.setColor(R.Mid, blend(T["separator"], win))
        p.setColor(R.Midlight, blend(T["fill"], win))
        p.setColor(R.Dark, blend(T["fill3"], win))
        p.setColor(R.Light, blend(T["control"], win))
        dis = blend(T["label3"], win)
        for role in (R.Text, R.ButtonText, R.WindowText):
            p.setColor(G.Disabled, role, dis)
        p.setColor(G.Inactive, R.Highlight, T["selection_inactive"])
        p.setColor(G.Inactive, R.HighlightedText, label)
        return p

    # ---------- 글자 ----------
    def base_pt(self) -> float:
        return QApplication.font().pointSizeF() or 9.75

    def zone(self, zone: str = "content") -> float:
        """구역 배율 = 기본 배율 × 사용자 설정 × (본문 구역만) 창 너비에 따른 자동 키움."""
        k = ZONE_BASE.get(zone, 1.0) * self.user_scale.get(zone, 1.0)
        if zone == "content":
            k *= self.grow
        return k

    def pt(self, style: str, zone: str = "content") -> float:
        """글자 단계 크기 (pt). 본문 14px 기준 비율 × 구역 배율. 가장 작은 글자도 11px 아래로는 안 내려감."""
        px = TOKENS[token(style)][0]
        base = self.base_pt()
        return max(base * MIN_PX / BODY_PX, base * px / BODY_PX * self.zone(zone))

    def set_user_scale(self, frame: float, content: float, map_: float, auto_grow: bool):
        self.user_scale = {"frame": frame, "content": content, "map": map_}
        self.auto_grow = auto_grow
        if not auto_grow:
            self.grow = 1.0

    def set_grow(self, k: float) -> bool:
        """창 너비에 따른 본문 키움. 0.025 단위로만 바꿔서 창을 끌 때 스타일시트를 너무 자주 다시 안 만듦.
        바뀌었으면 True (스타일시트 다시 적용함)."""
        k = round(k / 0.025) * 0.025 if self.auto_grow else 1.0
        if abs(k - self.grow) < 1e-6:
            return False
        self.grow = k
        if self._app is not None:
            self._app.setStyleSheet(self._qss())
            self.fontsChanged.emit()
        return True

    def font(self, style: str = "body", weight: int | None = None, tabular: bool = False,
             zone: str = "content") -> QFont:
        tk = token(style)
        _, w, spacing = TOKENS[tk]
        f = QFont(QApplication.font())
        if tk == "code":
            f.setFamilies([MONO, f.family()])
        f.setPointSizeF(self.pt(style, zone))
        f.setWeight(QFont.Weight(weight if weight is not None else w))
        if spacing:
            f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 100 + spacing)
        if tabular or tk == "num":
            try:  # 숫자 폭을 같게 (값이 바뀌어도 글자가 흔들리지 않게)
                f.setFeature(QFont.Tag("tnum"), 1)
            except (AttributeError, TypeError):
                pass
        return f

    # ---------- 아이콘 ----------
    def icon(self, name: str, checked_key: str | None = None, size: int = 18, color_key: str = "label2"):
        return icons.icon(name, self.c(color_key), self.c(checked_key) if checked_key else None,
                          self.c("label3"), size)

    def bind_icon(self, target, name: str, checked_key: str | None = None, size: int = 18,
                  color_key: str = "label2"):
        """테마가 바뀌면 아이콘 색도 다시 그림. target: QAction, QAbstractButton 등 setIcon 있는 것."""
        self._icon_bindings.append((target, name, checked_key, size, color_key))
        target.setIcon(self.icon(name, checked_key, size, color_key))

    def _refresh_icons(self):
        alive = []
        for b in self._icon_bindings:
            target, name, checked_key, size, color_key = b
            try:
                target.setIcon(self.icon(name, checked_key, size, color_key))
                alive.append(b)
            except RuntimeError:  # 이미 지워진 위젯
                pass
        self._icon_bindings = alive

    def _qss_icon(self, name: str, color: QColor, size: int = 14) -> str:
        d = os.path.join(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation),
                         "ui-icons")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"{name}-{color.name(QColor.NameFormat.HexArgb)[1:]}-{size}.png")
        if not os.path.exists(path):
            icons.pixmap(name, color, size, 2.0).save(path, "PNG")
        return path.replace("\\", "/")

    # ---------- 스타일시트 ----------
    def _qss(self) -> str:
        T = {k: css(v) for k, v in self.T.items() if isinstance(v, QColor)}
        c = self.c
        chev = self._qss_icon("chevron.up.chevron.down", c("label2"), 12)
        up = self._qss_icon("chevron.up", c("label2"), 10)
        down = self._qss_icon("chevron.down", c("label2"), 10)
        check = self._qss_icon("checkmark", c("on_accent"), 12)
        check_menu = self._qss_icon("checkmark", c("label"), 12)
        fs = {k: f"{self.pt(k):.2f}pt" for k in TEXT_STYLES}
        fr = {k: f"{self.pt(k, 'frame'):.2f}pt" for k in TEXT_STYLES}
        # 본문 구역(목록, 상세, 통계)은 content 배율, 나머지(메뉴, 도구 막대, 버튼, 설정 창)는 frame 배율
        zones = ("QWidget#Sidebar", "QWidget#Inspector", "QWidget#StatsPanel")
        zone_all = ", ".join(f"{z}, {z} QWidget" for z in zones)
        zone_btn = ", ".join(f"{z} QPushButton" for z in zones)
        roles = []
        for k in TEXT_STYLES:
            sel = f'QLabel[role="{k}"], ElidedLabel[role="{k}"]'
            roles.append(f"{sel} {{ font-size: {fr[k]}; }}")
            zsel = ", ".join(f'{z} QLabel[role="{k}"], {z} ElidedLabel[role="{k}"]' for z in zones)
            roles.append(f"{zsel} {{ font-size: {fs[k]}; }}")
        roles = "\n".join(roles)
        return f"""
QWidget {{ color: {T['label']}; font-size: {fr['body']}; }}
{zone_all} {{ font-size: {fs['body']}; }}
{zone_btn} {{ font-size: {fr['body']}; }}
QMainWindow, QDialog {{ background: {T['window']}; }}
QToolTip {{ background: {T['tooltip']}; color: {T['label']}; border: 1px solid {T['separator']};
            border-radius: 6px; padding: 4px 8px; }}

/* 통합 도구 막대 */
QToolBar#MainToolbar {{ background: {T['toolbar']}; border: none; border-bottom: 1px solid {T['divider']};
                        padding: 7px 10px; spacing: 4px; }}
QToolBar::separator {{ width: 14px; background: transparent; }}
QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 5px; }}
QToolButton:hover {{ background: {T['fill']}; }}
QToolButton:pressed {{ background: {T['fill2']}; }}
QToolButton:checked {{ background: {T['fill2']}; }}
QToolButton:disabled {{ background: transparent; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolBar#MainToolbar QToolButton:checked {{ background: transparent; }}
QToolBar#MainToolbar QToolButton:checked:hover {{ background: {T['fill']}; }}
QToolBar#MainToolbar QToolButton#ToggleButton {{ padding: 4px 9px 4px 7px; color: {T['label']}; }}
QToolBar#MainToolbar QToolButton#ToggleButton:checked {{ color: {T['accent']};
        background: {css(rgba(c('accent').name(), 0.15))}; }}
QToolBar#MainToolbar QToolButton#ToggleButton[tint="red"]:checked {{ color: {T['red_text']};
        background: {css(rgba(c('red').name(), 0.15))}; }}
QMenuBar {{ background: {T['toolbar']}; border: none; padding: 2px 6px 0 6px; }}
QMenuBar::item {{ background: transparent; padding: 4px 10px; border-radius: 5px; }}
QMenuBar::item:selected {{ background: {T['fill']}; }}
QMenuBar::item:pressed {{ background: {T['fill2']}; }}
QMenu {{ background: {T['menu']}; border: 1px solid {T['separator']}; padding: 5px; }}
QMenu::item {{ padding: 4px 24px 4px 24px; border-radius: 4px; }}
QMenu::item:selected {{ background: {T['accent']}; color: {T['on_accent']}; }}
QMenu::item:disabled {{ color: {T['label3']}; }}
QMenu::separator {{ height: 1px; background: {T['separator']}; margin: 5px 10px; }}
QMenu::indicator {{ width: 12px; height: 12px; left: 7px; }}
QMenu::indicator:checked {{ image: url({check_menu}); }}
QMenu::right-arrow {{ width: 0; }}

/* 버튼 */
QPushButton {{ background: {T['control']}; border: 1px solid {T['control_border']}; border-radius: 6px;
               padding: 4px 14px; min-height: 18px; }}
QPushButton:hover {{ background: {css(blend(c('fill'), blend(c('control'), c('window'))))}; }}
QPushButton:pressed {{ background: {T['fill3']}; }}
QPushButton:disabled {{ color: {T['label3']}; }}
QPushButton:default, QPushButton[primary="true"] {{ background: {T['accent']}; color: {T['on_accent']};
               border: 1px solid {T['accent']}; }}
QPushButton:default:pressed, QPushButton[primary="true"]:pressed {{ background: {T['accent_pressed']}; }}
QPushButton[primary="true"]:checked {{ background: {T['accent_pressed']}; }}
QPushButton[plain="true"] {{ background: transparent; border: none; color: {T['accent']}; padding: 2px 4px; }}

/* 입력 칸 */
QLineEdit, QAbstractSpinBox {{ background: {T['field']}; border: 1px solid {T['field_border']}; border-radius: 6px;
               padding: 4px 8px; selection-background-color: {T['selection']}; selection-color: {T['on_accent']}; }}
QLineEdit:focus, QAbstractSpinBox:focus {{ border: 2px solid {css(rgba(c('accent').name(), 0.7))}; padding: 3px 7px; }}
QLineEdit:disabled, QAbstractSpinBox:disabled {{ color: {T['label3']}; }}
QLineEdit#SearchField {{ background: {T['fill']}; border: 1px solid transparent; border-radius: 7px;
               padding: 4px 6px; }}
QLineEdit#SearchField:focus {{ background: {T['field']}; border: 2px solid {css(rgba(c('accent').name(), 0.7))};
               padding: 3px 5px; }}
QAbstractSpinBox {{ padding-right: 20px; }}
QAbstractSpinBox:focus {{ padding-right: 19px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 18px; border: none;
               background: transparent; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; margin: 3px 2px 0 0; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; margin: 0 2px 3px 0; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {T['fill']}; border-radius: 3px; }}
QAbstractSpinBox::up-arrow {{ image: url({up}); width: 9px; height: 9px; }}
QAbstractSpinBox::down-arrow {{ image: url({down}); width: 9px; height: 9px; }}

/* 팝업 버튼 */
QComboBox {{ background: {T['control']}; border: 1px solid {T['control_border']}; border-radius: 6px;
             padding: 4px 26px 4px 9px; min-height: 18px; }}
QComboBox:hover {{ background: {css(blend(c('fill'), blend(c('control'), c('window'))))}; }}
QComboBox:focus {{ border: 1px solid {css(rgba(c('accent').name(), 0.7))}; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 22px; border: none; }}
QComboBox::down-arrow {{ image: url({chev}); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {T['menu']}; border: 1px solid {T['separator']}; padding: 4px;
             outline: 0; selection-background-color: {T['accent']}; selection-color: {T['on_accent']}; }}

QCheckBox {{ spacing: 7px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border-radius: 4px; border: 1px solid {T['field_border']};
             background: {T['field']}; }}
QCheckBox::indicator:checked {{ background: {T['accent']}; border-color: {T['accent']}; image: url({check}); }}

/* 스크롤 막대 (얇게, 맥 오버레이 스크롤 느낌) */
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 2px 1px; }}
QScrollBar::handle:vertical {{ background: {T['fill3']}; border-radius: 3px; min-height: 32px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {T['label3']}; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 1px 2px; }}
QScrollBar::handle:horizontal {{ background: {T['fill3']}; border-radius: 3px; min-width: 32px; margin: 2px 0; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: {T['divider']}; }}
QWidget#SettingsBar {{ background: {T['window']}; }}

/* 영역 바탕 */
QWidget#Sidebar {{ background: {T['sidebar']}; }}
QWidget#Inspector, QWidget#InspectorBody {{ background: {T['content']}; }}
QWidget#StatsPanel {{ background: {T['sidebar']}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget#InspectorBody {{ background: {T['content']}; }}
QFrame#Card {{ background: {T['card']}; border: 1px solid {T['card_border']}; border-radius: 10px; }}
QFrame#RowSep {{ background: {T['separator']}; border: none; }}
QListView#AircraftList {{ background: transparent; border: none; outline: 0; }}
QDialog#Settings QWidget#Pane {{ background: {T['window']}; }}
QWidget#SettingsTabs {{ background: {T['toolbar']}; border-bottom: 1px solid {T['divider']}; }}
QToolButton#SettingsTab {{ padding: 4px 10px; color: {T['label2']}; }}
QToolButton#SettingsTab:checked {{ color: {T['accent']}; }}
QWidget#Sidebar QToolButton#SortButton {{ color: {T['label2']}; padding: 2px 4px; font-size: {fs['label']};
        font-weight: 500; }}
/* 좁은 창에서 지도 위에 뜨는 상세 카드, 목록 서랍 */
QWidget#Inspector[floating="true"] {{ border: 1px solid {T['separator']}; border-radius: 12px; }}
QWidget#Sidebar[drawer="true"] {{ border-right: 1px solid {T['separator']}; }}

/* 글자 단계 (크기는 구역별, 굵기와 색은 공통) */
{roles}
QLabel[role="headline"] {{ font-weight: 700; }}
QLabel[role="t1"] {{ font-weight: 700; }}
QLabel[role="t2"], QLabel[role="t3"] {{ font-weight: 600; }}
QLabel[role="num"], ElidedLabel[role="num"] {{ font-weight: 500; }}
QLabel[role="label"], ElidedLabel[role="label"] {{ font-weight: 500; color: {T['label2']}; }}
QLabel[role="sub"], ElidedLabel[role="sub"] {{ color: {T['label2']}; }}
QLabel[role="code"], ElidedLabel[role="code"] {{ font-weight: 500; font-family: "{MONO}"; color: {T['label2']}; }}
QLabel[weight="semibold"] {{ font-weight: 600; }}
QLabel[weight="bold"] {{ font-weight: 700; }}
QLabel[tone="secondary"] {{ color: {T['label2']}; }}
QLabel[tone="tertiary"] {{ color: {T['label2']}; }}
QLabel[tone="red"] {{ color: {T['red_text']}; }}
QLabel[tone="accent"] {{ color: {T['accent']}; }}
"""



def style_titlebar(w: QWidget):
    """윈도우 11: 제목 막대 색을 도구 막대와 같게 칠해서 맥의 통합 도구 막대처럼 보이게."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes
        hwnd = wintypes.HWND(int(w.winId()))
        dwm = ctypes.windll.dwmapi
        T = theme.T

        def setattr_(attr, value):
            v = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

        def colorref(c: QColor):
            return c.red() | (c.green() << 8) | (c.blue() << 16)

        setattr_(20, 1 if T["dark"] else 0)                    # DWMWA_USE_IMMERSIVE_DARK_MODE
        setattr_(35, colorref(blend(T["toolbar"], T["toolbar"])))  # DWMWA_CAPTION_COLOR
        setattr_(36, colorref(blend(T["label"], T["toolbar"])))    # DWMWA_TEXT_COLOR
    except Exception:
        pass


theme = ThemeManager()
