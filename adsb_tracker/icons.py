"""SF Symbols 느낌의 선 아이콘을 QPainter로 직접 그림.
SF Symbols는 Apple 기기 전용 라이선스라 쓰지 않고, 같은 규칙(24 격자, 둥근 끝, 일정한 선 굵기)으로 새로 그린 것."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

STROKE = 1.75  # 24 격자 기준 선 굵기 (SF Symbols Regular 정도)


def _plane_path() -> QPainterPath:
    # 위(북쪽)를 향한 비행기, 중심 (0,0), 길이 약 20
    pts = [(0, -10), (1.6, -6), (1.6, -2), (9, 3), (9, 5), (1.6, 3), (1.2, 7), (4, 9.5), (4, 10.5),
           (0, 9.5), (-4, 10.5), (-4, 9.5), (-1.2, 7), (-1.6, 3), (-9, 5), (-9, 3), (-1.6, -2), (-1.6, -6)]
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
    path.closeSubpath()
    return path


PLANE = _plane_path()


def _gear() -> QPainterPath:
    path = QPainterPath()
    teeth, r_out, r_in = 8, 9.6, 7.4
    pts = []
    for i in range(teeth):
        a = 2 * math.pi * i / teeth
        w = math.pi / teeth * 0.55
        for ang, r in ((a - w * 1.25, r_in), (a - w * 0.7, r_out), (a + w * 0.7, r_out), (a + w * 1.25, r_in)):
            pts.append(QPointF(12 + r * math.sin(ang), 12 - r * math.cos(ang)))
    path.addPolygon(QPolygonF(pts))
    path.closeSubpath()
    path.addEllipse(QPointF(12, 12), 3.1, 3.1)
    return path


def _draw(name: str, p: QPainter, col: QColor):
    pen = QPen(col, STROKE, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if name == "sidebar.left" or name == "sidebar.right":
        p.drawRoundedRect(QRectF(3, 5, 18, 14), 3, 3)
        x = 9 if name == "sidebar.left" else 15
        p.drawLine(QPointF(x, 5), QPointF(x, 19))
        p.setPen(QPen(col, STROKE * 0.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        xs = (5.3, 6.9) if name == "sidebar.left" else (17.1, 18.7)
        for y in (8.5, 11, 13.5):
            p.drawLine(QPointF(xs[0], y), QPointF(xs[1], y))
    elif name == "magnifyingglass":
        p.drawEllipse(QPointF(10.5, 10.5), 6, 6)
        p.drawLine(QPointF(15, 15), QPointF(20, 20))
    elif name == "arrow.clockwise":
        path = QPainterPath()
        path.arcMoveTo(QRectF(4.5, 4.5, 15, 15), 70)
        path.arcTo(QRectF(4.5, 4.5, 15, 15), 70, 300)
        p.drawPath(path)
        tip = QPointF(12 + 7.5 * math.cos(math.radians(70)), 12 - 7.5 * math.sin(math.radians(70)))
        p.drawPolyline(QPolygonF([tip + QPointF(-3.6, -2.6), tip, tip + QPointF(-2.2, 3.4)]))
    elif name == "gearshape":
        p.drawPath(_gear())
    elif name == "location":
        path = QPainterPath()
        path.addPolygon(QPolygonF([QPointF(19.5, 4.5), QPointF(4.5, 11), QPointF(11.5, 12.5),
                                   QPointF(13, 19.5)]))
        path.closeSubpath()
        p.drawPath(path)
    elif name == "location.fill":
        path = QPainterPath()
        path.addPolygon(QPolygonF([QPointF(19.5, 4.5), QPointF(4.5, 11), QPointF(11.5, 12.5),
                                   QPointF(13, 19.5)]))
        path.closeSubpath()
        p.setBrush(col)
        p.drawPath(path)
    elif name == "record.circle":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(12, 12), 4.2, 4.2)
    elif name == "shield":
        path = QPainterPath(QPointF(12, 3.5))
        path.cubicTo(QPointF(14.5, 5), QPointF(17, 5.6), QPointF(19.5, 5.6))
        path.lineTo(QPointF(19.5, 11))
        path.cubicTo(QPointF(19.5, 15.5), QPointF(16.5, 18.6), QPointF(12, 20.5))
        path.cubicTo(QPointF(7.5, 18.6), QPointF(4.5, 15.5), QPointF(4.5, 11))
        path.lineTo(QPointF(4.5, 5.6))
        path.cubicTo(QPointF(7, 5.6), QPointF(9.5, 5), QPointF(12, 3.5))
        p.drawPath(path)
        star = QPainterPath()
        for i in range(10):
            r = 3.6 if i % 2 == 0 else 1.5
            a = math.pi * i / 5
            pt = QPointF(12 + r * math.sin(a), 11.8 - r * math.cos(a))
            star.moveTo(pt) if i == 0 else star.lineTo(pt)
        star.closeSubpath()
        p.setPen(QPen(col, 0.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(col)
        p.drawPath(star)
    elif name == "point.topleft.down.curvedto.point.bottomright.up":
        path = QPainterPath(QPointF(6, 6))
        path.cubicTo(QPointF(6, 14), QPointF(18, 10), QPointF(18, 18))
        p.drawPath(path)
        p.setBrush(col)
        p.drawEllipse(QPointF(6, 5.5), 2.2, 2.2)
        p.drawEllipse(QPointF(18, 18.5), 2.2, 2.2)
    elif name == "xmark":
        p.drawLine(QPointF(7, 7), QPointF(17, 17))
        p.drawLine(QPointF(17, 7), QPointF(7, 17))
    elif name == "xmark.circle.fill":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        path = QPainterPath()
        path.addEllipse(QPointF(12, 12), 9, 9)
        cut = QPainterPathStroker()
        cut.setWidth(STROKE)
        cut.setCapStyle(Qt.PenCapStyle.RoundCap)
        x = QPainterPath(QPointF(8.8, 8.8))
        x.lineTo(QPointF(15.2, 15.2))
        x.moveTo(QPointF(15.2, 8.8))
        x.lineTo(QPointF(8.8, 15.2))
        p.drawPath(path.subtracted(cut.createStroke(x)))
    elif name == "plus":
        p.drawLine(QPointF(12, 5.5), QPointF(12, 18.5))
        p.drawLine(QPointF(5.5, 12), QPointF(18.5, 12))
    elif name == "minus":
        p.drawLine(QPointF(5.5, 12), QPointF(18.5, 12))
    elif name == "exclamationmark.triangle.fill":
        tri = QPainterPath()
        tri.moveTo(12, 3.5)
        tri.lineTo(21, 19.5)
        tri.lineTo(3, 19.5)
        tri.closeSubpath()
        stroker = QPainterPathStroker()
        stroker.setWidth(2.4)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        shape = tri.united(stroker.createStroke(tri))
        mark = QPainterPath()
        mark.addRoundedRect(QRectF(11, 8.5, 2, 6.5), 1, 1)
        mark.addEllipse(QPointF(12, 17), 1.15, 1.15)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawPath(shape.subtracted(mark))
    elif name == "airplane":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.translate(12, 12)
        p.rotate(45)
        p.scale(0.95, 0.95)
        p.drawPath(PLANE)
    elif name == "chevron.up.chevron.down":
        p.drawPolyline(QPolygonF([QPointF(8, 9.5), QPointF(12, 5.5), QPointF(16, 9.5)]))
        p.drawPolyline(QPolygonF([QPointF(8, 14.5), QPointF(12, 18.5), QPointF(16, 14.5)]))
    elif name == "chevron.down":
        p.drawPolyline(QPolygonF([QPointF(7, 9.5), QPointF(12, 14.5), QPointF(17, 9.5)]))
    elif name == "chevron.up":
        p.drawPolyline(QPolygonF([QPointF(7, 14.5), QPointF(12, 9.5), QPointF(17, 14.5)]))
    elif name == "checkmark":
        p.drawPolyline(QPolygonF([QPointF(6, 12.5), QPointF(10, 16.5), QPointF(18, 7.5)]))
    elif name == "arrow.right":
        p.drawLine(QPointF(5, 12), QPointF(19, 12))
        p.drawPolyline(QPolygonF([QPointF(13.5, 6.5), QPointF(19, 12), QPointF(13.5, 17.5)]))
    elif name == "scope":
        p.drawEllipse(QPointF(12, 12), 7, 7)
        for a, b in (((12, 2.5), (12, 6.5)), ((12, 17.5), (12, 21.5)), ((2.5, 12), (6.5, 12)),
                     ((17.5, 12), (21.5, 12))):
            p.drawLine(QPointF(*a), QPointF(*b))
        p.setBrush(col)
        p.drawEllipse(QPointF(12, 12), 1.4, 1.4)
    elif name == "globe":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawEllipse(QRectF(8.2, 3.5, 7.6, 17))
        p.drawLine(QPointF(3.5, 12), QPointF(20.5, 12))
    else:
        p.drawEllipse(QPointF(12, 12), 8, 8)


from PySide6.QtGui import QPainterPathStroker  # noqa: E402  (위 함수에서 사용)


def pixmap(name: str, color: QColor, size: int = 18, dpr: float = 2.0) -> QPixmap:
    px = int(round(size * dpr))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(px / 24.0, px / 24.0)
    _draw(name, p, QColor(color))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, normal: QColor, checked: QColor | None = None, disabled: QColor | None = None,
         size: int = 18) -> QIcon:
    """normal: 기본 색, checked: 켜졌을 때 색(토글 버튼), disabled: 비활성 색."""
    ic = QIcon()
    for dpr in (1.0, 1.5, 2.0):
        ic.addPixmap(pixmap(name, normal, size, dpr), QIcon.Mode.Normal, QIcon.State.Off)
        ic.addPixmap(pixmap(name, checked or normal, size, dpr), QIcon.Mode.Normal, QIcon.State.On)
        if disabled is not None:
            ic.addPixmap(pixmap(name, disabled, size, dpr), QIcon.Mode.Disabled, QIcon.State.Off)
            ic.addPixmap(pixmap(name, disabled, size, dpr), QIcon.Mode.Disabled, QIcon.State.On)
    return ic
