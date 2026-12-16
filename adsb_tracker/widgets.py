"""Apple HIG 스타일 위젯: 스위치, 세그먼트 컨트롤, 묶음 상자, 수치 타일, 둥근 사진, 지도 위 컨트롤, 비상 배너."""
from PySide6.QtCore import (Property, QEasingCurve, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget)

from . import icons
from .theme import theme


def label(text="", role=None, tone=None, weight=None, wrap=False, selectable=False) -> QLabel:
    """role: macOS 텍스트 스타일 이름, tone: secondary/tertiary/red/accent, weight: semibold/bold."""
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    if tone:
        lb.setProperty("tone", tone)
    if weight:
        lb.setProperty("weight", weight)
    lb.setWordWrap(wrap)
    if selectable:
        lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lb


def restyle(w: QWidget):
    """동적 속성을 바꾼 뒤 스타일시트를 다시 적용."""
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


class ElidedLabel(QLabel):
    """너비가 모자라면 끝을 …로 줄이는 한 줄 라벨. 전체 글은 툴팁으로."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full = ""
        self.setMinimumWidth(10)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, t):
        self._full = t or ""
        self.setToolTip(self._full if len(self._full) > 30 else "")
        self._apply()

    def text_full(self):
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply()

    def _apply(self):
        el = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(10, self.width()))
        QLabel.setText(self, el)


class Switch(QAbstractButton):
    """macOS 스위치 (regular 38x22, small 32x18)."""

    def __init__(self, checked=False, small=True, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._w, self._h = (32, 18) if small else (38, 22)
        self.setFixedSize(self._w, self._h)
        self._pos = 1.0 if checked else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_pos)
        self.toggled.connect(self._animate)

    def _set_pos(self, v):
        self._pos = float(v)
        self.update()

    def _animate(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def setChecked(self, on):
        super().setChecked(on)
        if not self.signalsBlocked():
            return
        self._pos = 1.0 if on else 0.0
        self.update()

    def sizeHint(self):
        return QSize(self._w, self._h)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self._w - 1, self._h - 1)
        off, on = theme.c("switch_off"), theme.c("accent")
        t = self._pos
        track = QColor(int(off.red() + (on.red() - off.red()) * t), int(off.green() + (on.green() - off.green()) * t),
                       int(off.blue() + (on.blue() - off.blue()) * t),
                       int(off.alpha() + (on.alpha() - off.alpha()) * t))
        if not self.isEnabled():
            track.setAlphaF(track.alphaF() * 0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = self._h - 4
        x = 2 + (self._w - 4 - d) * t
        p.setBrush(QColor(0, 0, 0, 40))
        p.drawEllipse(QRectF(x, 2.6, d, d))
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QRectF(x, 2, d, d))
        p.end()


class Segmented(QWidget):
    """macOS 세그먼트 컨트롤 (하나만 선택)."""
    currentChanged = Signal(int)

    def __init__(self, items, current=0, parent=None):
        super().__init__(parent)
        self.items = list(items)
        self._cur = current
        self._hover = -1
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def currentIndex(self):
        return self._cur

    def setCurrentIndex(self, i):
        if 0 <= i < len(self.items) and i != self._cur:
            self._cur = i
            self.update()
            self.currentChanged.emit(i)

    def _seg_w(self):
        fm = self.fontMetrics()
        return max(fm.horizontalAdvance(t) for t in self.items) + 26

    def sizeHint(self):
        return QSize(self._seg_w() * len(self.items) + 4, max(24, self.fontMetrics().height() + 10))

    def _index_at(self, x):
        i = int((x - 2) // self._seg_w())
        return i if 0 <= i < len(self.items) else -1

    def mouseMoveEvent(self, e):
        h = self._index_at(e.position().x())
        if h != self._hover:
            self._hover = h
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def mousePressEvent(self, e):
        i = self._index_at(e.position().x())
        if i >= 0:
            self.setCurrentIndex(i)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Left:
            self.setCurrentIndex(self._cur - 1)
        elif e.key() == Qt.Key.Key_Right:
            self.setCurrentIndex(self._cur + 1)
        else:
            super().keyPressEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        sw, h = self._seg_w(), self.height()
        track = QRectF(0, 0, sw * len(self.items) + 4, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c("seg_track"))
        p.drawRoundedRect(track, 7, 7)
        for i, t in enumerate(self.items):
            r = QRectF(2 + i * sw, 2, sw, h - 4)
            if i == self._cur:
                p.setBrush(theme.c("shadow"))
                p.drawRoundedRect(r.translated(0, 0.6), 5, 5)
                p.setBrush(theme.c("seg_thumb"))
                p.drawRoundedRect(r, 5, 5)
            elif i == self._hover:
                p.setBrush(theme.c("fill"))
                p.drawRoundedRect(r, 5, 5)
            elif i > 0 and i - 1 != self._cur:
                p.setPen(QPen(theme.c("separator"), 1))
                p.drawLine(QPointF(r.left(), r.top() + 4), QPointF(r.left(), r.bottom() - 4))
                p.setPen(Qt.PenStyle.NoPen)
            f = self.font()
            f.setWeight(f.Weight.DemiBold if i == self._cur else f.Weight.Normal)
            p.setFont(f)
            p.setPen(theme.c("label"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, t)
            p.setPen(Qt.PenStyle.NoPen)
        if self.hasFocus():
            p.setPen(QPen(theme.c("accent"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(track.adjusted(1, 1, -1, -1), 7, 7)
        p.end()


class Card(QFrame):
    """System Settings 스타일 묶음 상자. 줄마다 왼쪽 이름, 오른쪽 값/컨트롤, 사이에 얇은 선."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        self._rows = 0

    def _sep(self):
        if self._rows:
            s = QFrame()
            s.setObjectName("RowSep")
            s.setFixedHeight(1)
            wrap = QWidget()
            wl = QHBoxLayout(wrap)
            wl.setContentsMargins(10, 0, 10, 0)
            wl.addWidget(s)
            self._lay.addWidget(wrap)
        self._rows += 1

    def add_row(self, name, widget=None, min_h=36) -> QWidget:
        self._sep()
        row = QWidget()
        row.setMinimumHeight(min_h)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(12, 6, 12, 6)
        rl.setSpacing(12)
        name_lbl = name if isinstance(name, QWidget) else label(name)
        rl.addWidget(name_lbl)
        rl.addStretch(1)
        if widget is not None:
            rl.addWidget(widget)
        self._lay.addWidget(row)
        return row

    def add_widget(self, widget, margins=(12, 8, 12, 8)):
        self._sep()
        row = QWidget()
        rl = QVBoxLayout(row)
        rl.setContentsMargins(*margins)
        rl.addWidget(widget)
        self._lay.addWidget(row)
        return row


class InfoCard(Card):
    """읽기 전용 정보 묶음 (이름: 보조 색, 값: 기본 색, 오른쪽 정렬)."""

    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.values = {}
        for key, name in rows:
            v = label("-", selectable=True)
            v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            v.setWordWrap(True)
            n = label(name, tone="secondary")
            n.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
            row = self.add_row(n, None, min_h=32)
            row.layout().addWidget(v, 3)
            self.values[key] = v

    def set(self, key, text):
        self.values[key].setText(text if text not in (None, "") else "-")

    def get(self, key):
        return self.values[key].text()


class StatTile(QFrame):
    """작은 수치 카드: 위에 이름(작게), 가운데 큰 값 + 단위, 아래 보조 값."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(1)
        self.title = label(title, role="footnote", tone="secondary", weight="semibold")
        self.value = label("-", role="title3", weight="semibold")
        self.sub = label(" ", role="footnote", tone="secondary")
        lay.addWidget(self.title)
        lay.addWidget(self.value)
        lay.addWidget(self.sub)

    def set(self, value, unit="", sub=""):
        if unit and value not in ("-", ""):
            c = theme.c("label2").name()
            self.value.setText(f"{value}<span style='font-size:small; color:{c}'> {unit}</span>")
        else:
            self.value.setText(value)
        self.sub.setText(sub or " ")


class RoundedImage(QWidget):
    """둥근 모서리로 잘라 꽉 채워(가운데 기준) 보여주는 사진. 없으면 비행기 아이콘과 안내 글."""
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pix: QPixmap | None = None
        self._text = ""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumHeight(120)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return int(w * 0.6)

    def sizeHint(self):
        return QSize(300, 180)

    def set_pixmap(self, pix):
        self._pix = pix
        self._text = ""
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update()

    def set_text(self, t):
        self._pix = None
        self._text = t
        self.unsetCursor()
        self.update()

    def mousePressEvent(self, e):
        if self._pix is not None:
            self.clicked.emit()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r, 10, 10)
        p.setClipPath(path)
        if self._pix is not None and not self._pix.isNull():
            pw, ph = self._pix.width(), self._pix.height()
            s = max(r.width() / pw, r.height() / ph)
            sw, sh = r.width() / s, r.height() / s
            p.drawPixmap(r, self._pix, QRectF((pw - sw) / 2, (ph - sh) / 2, sw, sh))
        else:
            p.fillRect(r, theme.c("card"))
            ic = icons.pixmap("airplane", theme.c("label3"), 34, self.devicePixelRatioF())
            p.drawPixmap(QPointF(r.center().x() - 17, r.center().y() - 26), ic)
            if self._text:
                p.setPen(theme.c("label2"))
                p.setFont(theme.font("footnote"))
                p.drawText(r.adjusted(8, 0, -8, -14), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                           self._text)
        p.setClipping(False)
        p.setPen(QPen(theme.c("card_border"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        p.end()


def draw_material(p: QPainter, r: QRectF, radius: float, fill: QColor | None = None):
    """지도 위 반투명 카드 (Apple Maps 컨트롤 느낌): 옅은 그림자 + 반투명 바탕 + 얇은 테두리."""
    p.setPen(Qt.PenStyle.NoPen)
    sh = theme.c("shadow")
    for i, a in ((3, 0.18), (2, 0.28), (1, 0.4)):
        c = QColor(sh)
        c.setAlphaF(sh.alphaF() * a)
        p.setBrush(c)
        p.drawRoundedRect(r.adjusted(-i * 0.5, -i * 0.2, i * 0.5, i * 0.9), radius + i * 0.5, radius + i * 0.5)
    p.setBrush(fill or theme.c("material"))
    p.setPen(QPen(theme.c("material_border"), 1))
    p.drawRoundedRect(r, radius, radius)


class MapZoomControl(QWidget):
    """지도 오른쪽 아래 확대/축소 버튼 (세로 캡슐)."""
    zoomIn = Signal()
    zoomOut = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(38, 76)
        self.setMouseTracking(True)
        self._hover = -1
        self._down = -1
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("확대 / 축소  (Ctrl + = / Ctrl + -)")

    def _idx(self, y):
        return 0 if y < self.height() / 2 else 1

    def mouseMoveEvent(self, e):
        i = self._idx(e.position().y())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def mousePressEvent(self, e):
        self._down = self._idx(e.position().y())
        self.update()

    def mouseReleaseEvent(self, e):
        i = self._idx(e.position().y())
        if i == self._down:
            (self.zoomIn if i == 0 else self.zoomOut).emit()
        self._down = -1
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(3, 2, 32, 70)
        draw_material(p, r, 9)
        for i in (0, 1):
            seg = QRectF(r.left(), r.top() + i * 35, r.width(), 35)
            if i in (self._hover, self._down):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.c("fill2") if i == self._down else theme.c("fill"))
                path = QPainterPath()
                path.addRoundedRect(r, 9, 9)
                p.save()
                p.setClipPath(path)
                p.drawRect(seg)
                p.restore()
            pm = icons.pixmap("plus" if i == 0 else "minus", theme.c("material_label"), 16, self.devicePixelRatioF())
            p.drawPixmap(QPointF(seg.center().x() - 8, seg.center().y() - 8), pm)
        p.setPen(QPen(theme.c("separator"), 1))
        p.drawLine(QPointF(r.left() + 7, r.top() + 35), QPointF(r.right() - 7, r.top() + 35))
        p.end()


class EmergencyBanner(QWidget):
    """지도 위쪽 가운데에 뜨는 비상 알림 배너 (모달 경고창 대신 인라인 배너, HIG 권장)."""
    showRequested = Signal()
    muteRequested = Signal()
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(22, 22)
        lay.addWidget(self.icon)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = label("비상 신호", weight="bold")
        self.text = ElidedLabel("")
        self.title.setStyleSheet("color: white;")
        self.text.setStyleSheet("color: rgba(255,255,255,0.88);")
        col.addWidget(self.title)
        col.addWidget(self.text)
        lay.addLayout(col, 1)
        from PySide6.QtWidgets import QPushButton, QToolButton
        self.show_btn = QPushButton("보기")
        self.show_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_btn.clicked.connect(self.showRequested)
        # 같은 비행기, 같은 스쿼크는 30분 동안 다시 안 띄움 (스쿼크가 바뀌면 다시 알림)
        self.mute_btn = QPushButton("30분 무시")
        self.mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute_btn.setToolTip("지금 뜬 비상 비행기를 30분 동안 다시 알리지 않아요. 스쿼크가 바뀌면 다시 알려요")
        self.mute_btn.clicked.connect(self.muteRequested)
        self.close_btn = QToolButton()
        self.close_btn.setToolTip("닫기")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self._close)
        lay.addWidget(self.show_btn)
        lay.addWidget(self.mute_btn)
        lay.addWidget(self.close_btn)
        self._restyle()
        theme.changed.connect(self._restyle)
        self.hide()

    def _restyle(self):
        red = theme.c("red")
        self.icon.setPixmap(icons.pixmap("exclamationmark.triangle.fill", QColor("white"), 22,
                                         self.devicePixelRatioF()))
        self.close_btn.setIcon(icons.icon("xmark", QColor(255, 255, 255, 220), size=14))
        self.show_btn.setStyleSheet(
            f"QPushButton {{ background: white; color: {red.name()}; border: none; border-radius: 6px;"
            f" padding: 4px 14px; font-weight: 600; }}"
            f"QPushButton:pressed {{ background: rgba(255,255,255,0.8); }}")
        self.mute_btn.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.18); color: white; border: none; border-radius: 6px;"
            " padding: 4px 10px; }"
            "QPushButton:hover { background: rgba(255,255,255,0.28); }")
        self.close_btn.setStyleSheet("QToolButton { border-radius: 6px; padding: 4px; }"
                                     "QToolButton:hover { background: rgba(255,255,255,0.18); }")
        self.update()

    def set_message(self, title, text):
        self.title.setText(title)
        self.text.setText(text)

    def _close(self):
        self.hide()
        self.closed.emit()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        red = theme.c("red")
        red.setAlphaF(0.96)
        draw_material(p, QRectF(self.rect()).adjusted(2, 1, -2, -3), 12, red)
        p.end()
