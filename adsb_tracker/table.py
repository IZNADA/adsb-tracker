"""사이드바 비행기 목록: 데이터 모델 + 두 줄짜리 목록 그리기 (Apple 사이드바/메일 목록 스타일)."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QRectF, QSize, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from .geo import bearing_deg, haversine_nm
from .icons import PLANE
from .theme import theme

COLUMNS = ["편명", "등록번호", "기종", "고도(ft)", "속도(kt)", "방향", "스쿼크", "거리(nm)"]
HOME = [None]  # 내 위치 (lat, lon). 지도에서 정하면 mainwindow가 넣어 줌
COMPASS = ["북", "북동", "동", "남동", "남", "남서", "서", "북서"]


def home_dist(ac):
    """내 위치에서 (거리 해리, 방위 도) 또는 None."""
    h = HOME[0]
    if not h or ac.lat is None:
        return None
    return haversine_nm(h[0], h[1], ac.lat, ac.lon), bearing_deg(h[0], h[1], ac.lat, ac.lon)

AC_ROLE = Qt.ItemDataRole.UserRole + 2
# 정렬 선택지: (이름, 열, 순서)
SORTS = [("고도 높은 순", 3, Qt.SortOrder.DescendingOrder), ("고도 낮은 순", 3, Qt.SortOrder.AscendingOrder),
         ("속도 빠른 순", 4, Qt.SortOrder.DescendingOrder), ("편명 순", 0, Qt.SortOrder.AscendingOrder),
         ("기종 순", 2, Qt.SortOrder.AscendingOrder), ("내 위치에서 가까운 순", 7, Qt.SortOrder.AscendingOrder)]


class AircraftTableModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        ac = self.rows[index.row()]
        c = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if c == 0:
                return ac.flight or "-"
            if c == 1:
                return ac.reg or "-"
            if c == 2:
                return ac.type or "-"
            if c == 3:
                return "지상" if ac.ground else (f"{ac.alt:,}" if ac.alt is not None else "-")
            if c == 4:
                return f"{ac.gs:.0f}" if ac.gs is not None else "-"
            if c == 5:
                return f"{ac.track:.0f}°" if ac.track is not None else "-"
            if c == 6:
                return ac.squawk or "-"
            if c == 7:
                d = home_dist(ac)
                return f"{d[0]:.0f}" if d else "-"
        elif role == Qt.ItemDataRole.UserRole:  # 정렬용 값
            return [ac.flight, ac.reg, ac.type, -1 if ac.ground else (ac.alt if ac.alt is not None else -2),
                    ac.gs or 0, ac.track or 0, ac.squawk, (home_dist(ac) or (1e9,))[0]][c]
        elif role == Qt.ItemDataRole.UserRole + 1:
            return ac.hex
        elif role == AC_ROLE:
            return ac
        elif role == Qt.ItemDataRole.TextAlignmentRole and c >= 3:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class SortProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSortRole(Qt.ItemDataRole.UserRole)

    def lessThan(self, left, right):
        a = left.data(Qt.ItemDataRole.UserRole)
        b = right.data(Qt.ItemDataRole.UserRole)
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)


class AircraftDelegate(QStyledItemDelegate):
    """한 줄에 비행기 하나: 왼쪽 고도색 비행기 모양, 위 줄 편명 + 고도, 아래 줄 기종/등록번호 + 속도."""

    def _fonts(self):
        return (theme.font("body", 600), theme.font("body", 500, tabular=True),
                theme.font("subheadline"), theme.font("subheadline", tabular=True), theme.font("caption2", 600))

    def sizeHint(self, opt, idx):
        f1, _, f2, _, _ = self._fonts()
        h = QFontMetricsF(f1).height() + QFontMetricsF(f2).height() + 16
        return QSize(200, int(h))

    def paint(self, p: QPainter, opt, idx):
        from .mapview import alt_color
        ac = idx.data(AC_ROLE)
        if ac is None:
            return
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f_title, f_num, f_sub, f_subnum, f_badge = self._fonts()
        r = QRectF(opt.rect).adjusted(10, 1, -10, -1)
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        focused = selected and opt.widget is not None and opt.widget.hasFocus()
        hover = bool(opt.state & QStyle.StateFlag.State_MouseOver)
        p.setPen(Qt.PenStyle.NoPen)
        if selected:
            p.setBrush(theme.c("selection") if focused else theme.c("selection_inactive"))
            p.drawRoundedRect(r, 6, 6)
        elif hover:
            p.setBrush(theme.c("fill"))
            p.drawRoundedRect(r, 6, 6)

        on_accent = focused
        c1 = theme.c("on_accent") if on_accent else theme.c("label")
        c2 = QColor(255, 255, 255, 200) if on_accent else theme.c("label2")
        emer = ac.emergency_text()

        # 비행기 모양 (지도와 같은 고도색, 같은 방향)
        cx, cy = r.left() + 16, r.center().y()
        p.save()
        p.translate(cx, cy)
        if ac.track is not None:
            p.rotate(ac.track)
        p.scale(0.72, 0.72)
        p.setPen(QPen(QColor(255, 255, 255, 230) if on_accent else theme.c("plane_outline"), 1.1))
        p.setBrush(theme.c("red") if emer else alt_color(ac.alt, ac.ground))
        p.drawPath(PLANE)
        p.restore()

        x0, x1 = r.left() + 34, r.right() - 10
        fm1, fm2 = QFontMetricsF(f_title), QFontMetricsF(f_sub)
        top = r.top() + 7
        line1 = QRectF(x0, top, x1 - x0, fm1.height())
        line2 = QRectF(x0, top + fm1.height() + 1, x1 - x0, fm2.height())

        # 오른쪽 숫자 (고도 / 속도)
        alt_txt = "지상" if ac.ground else (f"{ac.alt:,} ft" if ac.alt is not None else "-")
        gs_txt = f"{ac.gs:.0f} kt" if ac.gs is not None else ""
        d = home_dist(ac)
        if d:  # 내 위치에서 거리, 방위
            gs_txt = f"{d[0]:.0f}nm {COMPASS[int((d[1] + 22.5) // 45) % 8]}" + ("  ·  " + gs_txt if gs_txt else "")
        p.setFont(f_num)
        p.setPen(c1)
        aw = QFontMetricsF(f_num).horizontalAdvance(alt_txt)
        p.drawText(line1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, alt_txt)
        p.setFont(f_subnum)
        p.setPen(c2)
        gw = QFontMetricsF(f_subnum).horizontalAdvance(gs_txt)
        p.drawText(line2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, gs_txt)

        # 편명 + 배지
        title = ac.flight or ac.reg or ac.hex.upper()
        p.setFont(f_title)
        p.setPen(theme.c("red") if emer and not on_accent else c1)
        room = line1.width() - aw - 10
        badge = ("7500" if ac.squawk == "7500" else ac.squawk or "비상") if emer else ("군용" if ac.military else "")
        bw = QFontMetricsF(f_badge).horizontalAdvance(badge) + 10 if badge else 0
        t = fm1.elidedText(title, Qt.TextElideMode.ElideRight, max(20, room - (bw + 6 if badge else 0)))
        p.drawText(line1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, t)
        if badge:
            tw = fm1.horizontalAdvance(t)
            bh = QFontMetricsF(f_badge).height() + 1
            br = QRectF(line1.left() + tw + 6, line1.center().y() - bh / 2, bw, bh)
            col = theme.c("red") if emer else theme.c("orange")
            p.setPen(Qt.PenStyle.NoPen)
            if on_accent:
                p.setBrush(QColor(255, 255, 255, 60))
            else:
                col.setAlphaF(0.18)
                p.setBrush(col)
            p.drawRoundedRect(br, bh / 2, bh / 2)
            p.setFont(f_badge)
            col.setAlphaF(1.0)
            p.setPen(theme.c("on_accent") if on_accent else col)
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge)

        # 아래 줄: 기종 · 등록번호
        sub = "  ·  ".join(s for s in (ac.type, ac.reg if ac.flight else "", ac.hex.upper() if not ac.reg else "")
                           if s)
        p.setFont(f_sub)
        p.setPen(c2)
        p.drawText(line2, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fm2.elidedText(sub or "-", Qt.TextElideMode.ElideRight, max(20, line2.width() - gw - 10)))
        p.restore()
