"""통계 창 (보기 → 통계). 지금 받아 둔 비행기만 세는 대략 수치. 추가 API 호출 없음."""
from collections import Counter

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout, QWidget

from .standing import split_callsign


def compute(aircraft, airline_name=None) -> dict:
    acs = list(aircraft)
    air = [a for a in acs if not a.ground]
    bands = Counter()
    for a in air:
        if a.alt is None:
            continue
        bands["1만 ft 아래" if a.alt < 10000 else "1만 ~ 3만 ft" if a.alt < 30000 else "3만 ft 이상"] += 1
    types = Counter(a.type for a in acs if a.type)
    lines = Counter()
    for a in acs:
        code, _ = split_callsign(a.flight or "")
        if code:
            lines[code] += 1
    top_lines = []
    for code, n in lines.most_common(8):
        name = airline_name(code) if airline_name else None
        top_lines.append((f"{code} {name}" if name else code, n))
    return {"total": len(acs), "air": len(air), "ground": len(acs) - len(air),
            "military": sum(1 for a in acs if a.military),
            "emergency": sum(1 for a in acs if a.emergency_text()),
            "bands": bands, "types": types.most_common(8), "airlines": top_lines}


def to_html(s: dict) -> str:
    def rows(items):
        return "".join(f"<tr><td>{k}</td><td align='right'>&nbsp;&nbsp;{v:,}</td></tr>" for k, v in items) or \
            "<tr><td>-</td></tr>"
    bands = [(k, s["bands"].get(k, 0)) for k in ("1만 ft 아래", "1만 ~ 3만 ft", "3만 ft 이상")]
    return (f"<p><b>대략</b>: 지금 받아 둔 비행기만 센 값이에요 (보이는 지역, 데이터 출처에 따라 달라짐)</p>"
            f"<table>{rows([('전체', s['total']), ('비행 중', s['air']), ('지상', s['ground']), ('군용', s['military']), ('비상 스쿼크', s['emergency'])])}</table>"
            f"<p><b>고도</b></p><table>{rows(bands)}</table>"
            f"<p><b>많은 기종</b></p><table>{rows(s['types'])}</table>"
            f"<p><b>많은 항공사 (편명 앞 3글자)</b></p><table>{rows(s['airlines'])}</table>")


class StatsDialog(QDialog):
    def __init__(self, get_aircraft, airline_name=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("통계 (대략)")
        self._get, self._name = get_aircraft, airline_name
        lay = QVBoxLayout(self)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.label)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(5000)
        self.refresh()

    def refresh(self):
        self.label.setText(to_html(compute(self._get(), self._name)))


class StatsPanel(QWidget):
    """32:9 같은 아주 긴 화면에서 오른쪽 끝에 붙는 통계 칸 (화면 안 비행기만)."""

    def __init__(self, get_aircraft, airline_name=None, parent=None):
        super().__init__(parent)
        self.setObjectName("StatsPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(240)
        self._get, self._name = get_aircraft, airline_name
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        head = QLabel("통계")
        head.setProperty("role", "t3")
        lay.addWidget(head)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.label, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(5000)
        self.refresh()

    def refresh(self):
        if self.isVisible():
            self.label.setText(to_html(compute(self._get(), self._name)))

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
