"""선택한 비행기 상세정보: 실시간 값 + 기체 정보, 노선, 사진 (모두 무료 API)."""
import json

from PySide6.QtCore import QObject, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QBoxLayout, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QStackedLayout, QToolButton,
                               QVBoxLayout, QWidget)

import html

from . import icons, placenames
from .net import APP_NAME, APP_VERSION, Net
from .theme import theme
from .widgets import ElidedLabel, InfoCard, RoundedImage, StatTile, label, restyle


class Lookup(QObject):
    """adsbdb(기체), standing-data(노선, 항공사), planespotters / airport-data(사진) 조회 + 캐시."""
    aircraftInfo = Signal(str, object)   # hex, dict|None
    routeInfo = Signal(str, object)      # callsign, dict|None
    photo = Signal(str, object, str, str)  # hex, QPixmap|None, credit, link

    def __init__(self, parent=None):
        super().__init__(parent)
        self.planespotters_contact = ""
        self._ac, self._route, self._photo = {}, {}, {}
        self.sd = None
        self._waiting = set()

    def aircraft(self, hex_):
        if hex_ in self._ac:
            self.aircraftInfo.emit(hex_, self._ac[hex_])
            return

        def done(status, data, err):
            info = None
            if status == 200:
                try:
                    r = json.loads(data).get("response")
                    info = r.get("aircraft") if isinstance(r, dict) else None
                except Exception:
                    info = None
            if status in (200, 404):
                self._ac[hex_] = info
            self.aircraftInfo.emit(hex_, info)

        Net.instance().get(f"https://api.adsbdb.com/v0/aircraft/{hex_}", done)

    def set_standing(self, sd):
        """standing-data 캐시 연결 (노선, 공항, 항공사). adsbdb 노선은 안 씀 (정확도 문제)."""
        self.sd = sd
        sd.ready.connect(self._on_sd_ready)

    def _on_sd_ready(self, _path):
        for cs in list(self._waiting):
            self._waiting.discard(cs)
            self.route(cs)

    def airline(self, callsign):
        return self.sd.airline(callsign) if self.sd else None

    def route(self, callsign):
        """routeInfo(callsign, {'origin','destination','airports','codes','airline'} | None)"""
        if not callsign or not self.sd:
            self.routeInfo.emit(callsign, None)
            return
        state, info = self.sd.route(callsign)
        if state == "pending":
            self._waiting.add(callsign)
            return
        if info:
            aps = [a or {"icao_code": c} for a, c in zip(info["airports"], info["codes"])]
            info = dict(info, origin=aps[0], destination=aps[-1], stops=aps[1:-1],
                        airline=self.sd.airline(callsign) or {})
        self.routeInfo.emit(callsign, info)

    def photo_for(self, hex_, fallback_url=None):
        if hex_ in self._photo:
            self.photo.emit(hex_, *self._photo[hex_])
            return
        chain = []
        if self.planespotters_contact.strip():
            chain.append("planespotters")
        if fallback_url:
            chain.append(("direct", fallback_url))
        chain.append("airportdata")
        self._next_photo(hex_, chain)

    def _next_photo(self, hex_, chain):
        if not chain:
            self._photo[hex_] = (None, "사진 없음", "")
            self.photo.emit(hex_, None, "사진 없음", "")
            return
        step = chain.pop(0)
        if step == "planespotters":
            ua = f"{APP_NAME}/{APP_VERSION} (+{self.planespotters_contact.strip()})"

            def done(status, data, err):
                try:
                    ph = json.loads(data).get("photos") or [] if status == 200 else []
                except Exception:
                    ph = []
                if ph:
                    p = ph[0]
                    src = (p.get("thumbnail_large") or p.get("thumbnail") or {}).get("src")
                    if src:
                        self._load_image(hex_, src, f"© {p.get('photographer', '')} / planespotters.net",
                                         p.get("link", ""), chain)
                        return
                self._next_photo(hex_, chain)

            Net.instance().get(f"https://api.planespotters.net/pub/photos/hex/{hex_}", done, user_agent=ua)
        elif step == "airportdata":
            def done(status, data, err):
                try:
                    d = json.loads(data).get("data") or [] if status == 200 else []
                except Exception:
                    d = []
                if d and d[0].get("image"):
                    self._load_image(hex_, d[0]["image"], f"© {d[0].get('photographer', '')} / airport-data.com",
                                     d[0].get("link", ""), chain)
                else:
                    self._next_photo(hex_, chain)

            Net.instance().get(f"https://www.airport-data.com/api/ac_thumb.json?m={hex_.upper()}&n=1", done)
        else:
            self._load_image(hex_, step[1], "", step[1], chain)

    def _load_image(self, hex_, url, credit, link, chain):
        def done(status, data, err):
            pix = QPixmap()
            if status == 200 and pix.loadFromData(data):
                self._photo[hex_] = (pix, credit, link)
                self.photo.emit(hex_, pix, credit, link)
            else:
                self._next_photo(hex_, chain)

        Net.instance().get(url, done)


def _fmt(v, unit="", digits=0):
    if v is None:
        return "-"
    return f"{v:,.{digits}f}{unit}"


def _compass(deg):
    if deg is None:
        return ""
    names = ["북", "북동", "동", "남동", "남", "남서", "서", "북서"]
    return names[int((deg % 360 + 22.5) // 45) % 8]


class DetailPanel(QWidget):
    """오른쪽 인스펙터 (macOS 인스펙터 패널 스타일).
    머리(이름, 노선, 닫기) → 따라가기 → 사진 → 수치 타일 3개 → 묶음 상자(비행, 기체, 위치)."""
    followRequested = Signal()
    closeRequested = Signal()
    names_toggled = Signal(bool)  # 노선 지명 한국어 켬/끔 (설정에 저장)
    routeLine = Signal(object)    # [(lat, lon, 코드)...] 또는 None (위치 확인된 노선만)

    def __init__(self, lookup: Lookup, parent=None):
        super().__init__(parent)
        self.setObjectName("Inspector")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.lookup = lookup
        self.hex = None
        self.korean_names = True  # 노선 도시 이름을 한국어로 (표에 없으면 영어)
        self._route_cs = None
        self._route_info = None
        self._route_state = ""
        self._route_ok = None
        self._type_src = ""
        self._link = ""
        self._following = False

        outer = QStackedLayout(self)
        # ----- 빈 상태 -----
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.setContentsMargins(24, 24, 24, 24)
        el.addStretch(1)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_icon)
        el.addSpacing(6)
        t = label("선택한 비행기 없음", role="t3")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(t)
        s = label("지도나 목록에서 비행기를 클릭하면\n여기에 자세한 정보가 나와요.", role="body", tone="secondary",
                  wrap=True)
        s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(s)
        el.addStretch(2)
        outer.addWidget(empty)

        # ----- 내용 (스크롤) -----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("InspectorBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(16, 14, 16, 18)
        lay.setSpacing(0)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        self._stack = outer
        # 두 묶음: 위(머리, 사진, 수치) / 아래(비행, 기체, 위치). 아주 긴 화면에선 좌우 2단 (set_two_columns)
        root = lay
        self._cols = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._cols.setSpacing(0)
        root.addLayout(self._cols)
        lay = QVBoxLayout()
        lay.setSpacing(0)
        self._cols.addLayout(lay)

        # 머리
        top = QHBoxLayout()
        top.setSpacing(6)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.title = label("", role="t1", selectable=True)
        self.badges = label("", role="label")
        self.badges.setTextFormat(Qt.TextFormat.RichText)
        title_col.addWidget(self.title)
        title_col.addWidget(self.badges)
        top.addLayout(title_col, 1)
        self.close_btn = QToolButton()
        self.close_btn.setToolTip("선택 해제  (Esc)")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setIconSize(QSize(18, 18))
        theme.bind_icon(self.close_btn, "xmark.circle.fill", size=18, color_key="label3")
        self.close_btn.clicked.connect(self.closeRequested)
        top.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)
        lay.addSpacing(8)

        # 노선 (출발 → 도착)
        self.route = label("", role="body", wrap=True)
        self.route.setTextFormat(Qt.TextFormat.RichText)
        self.route.linkActivated.connect(self._on_route_link)  # '한국어 / English' 바꾸기
        lay.addWidget(self.route)
        lay.addSpacing(12)

        self.follow_btn = QPushButton("따라가기")
        self.follow_btn.setProperty("primary", True)
        self.follow_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.follow_btn.setIconSize(QSize(15, 15))
        self.follow_btn.setMinimumHeight(30)
        self.follow_btn.clicked.connect(self.followRequested)
        lay.addWidget(self.follow_btn)
        lay.addSpacing(14)

        # 사진
        self.photo = RoundedImage()
        self.photo.clicked.connect(self._open_link)
        lay.addWidget(self.photo)
        lay.addSpacing(4)
        self.credit = ElidedLabel("")
        self.credit.setProperty("role", "sub")
        self.credit.setProperty("tone", "secondary")
        lay.addWidget(self.credit)
        lay.addSpacing(12)

        # 수치 타일
        tiles = QHBoxLayout()
        tiles.setSpacing(8)
        self.t_alt, self.t_gs, self.t_trk = StatTile("고도"), StatTile("속도"), StatTile("방향")
        for t in (self.t_alt, self.t_gs, self.t_trk):
            tiles.addWidget(t, 1)
        lay.addLayout(tiles)
        lay.addStretch(1)
        lay = QVBoxLayout()
        lay.setSpacing(0)
        self._cols.addLayout(lay)

        # 묶음 상자
        self.fields = {}
        for name, rows in (("비행", [("callsign", "편명"), ("airline", "항공사"), ("vrate", "상승/하강"),
                                     ("squawk", "스쿼크")]),
                           ("기체", [("type", "기종"), ("reg", "등록번호"), ("owner", "등록 소유자"),
                                     ("hex", "ICAO 코드")]),
                           ("위치", [("pos", "좌표"), ("source", "데이터 출처")])):
            lay.addSpacing(18)
            h = label(name, role="t3")
            h.setContentsMargins(4, 0, 0, 0)
            lay.addWidget(h)
            lay.addSpacing(6)
            card = InfoCard(rows)
            lay.addWidget(card)
            self.fields.update(card.values)
        # 데이터 출처, 라이선스 표기
        lay.addSpacing(14)
        self.sources_note = label("", role="sub", wrap=True)
        self.sources_note.setContentsMargins(4, 0, 4, 0)
        lay.addWidget(self.sources_note)
        lay.addStretch(1)
        root.addStretch(1)

        lookup.aircraftInfo.connect(self._on_aircraft)
        lookup.routeInfo.connect(self._on_route)
        lookup.photo.connect(self._on_photo)
        theme.changed.connect(self._on_theme)
        theme.fontsChanged.connect(self._on_theme)
        self._on_theme()
        self.set_aircraft(None)

    # ---------- 모양 ----------
    def _on_theme(self):
        self.empty_icon.setPixmap(icons.pixmap("airplane", theme.c("label3"), 44, self.devicePixelRatioF()))
        self._paint_follow()
        self._render_route()
        if self.hex:
            from_store = getattr(self, "_last_ac", None)
            if from_store is not None:
                self.refresh(from_store)

    def set_two_columns(self, on: bool):
        """아주 긴 화면(32:9): 위 묶음과 아래 묶음을 좌우로 나란히."""
        self._cols.setDirection(QBoxLayout.Direction.LeftToRight if on else QBoxLayout.Direction.TopToBottom)
        self._cols.setSpacing(24 if on else 0)
        self._cols.setStretch(0, 1 if on else 0)
        self._cols.setStretch(1, 1 if on else 0)

    def update_fonts(self):
        """프로그램 글꼴이 바뀌면 호출 (글자 크기는 스타일시트가 맡으므로 다시 그리기만)."""
        self._on_theme()

    def set_following(self, on: bool):
        self._following = bool(on)
        self._paint_follow()

    def _paint_follow(self):
        on = self._following
        self.follow_btn.setText("따라가는 중" if on else "따라가기")
        self.follow_btn.setIcon(icons.icon("location.fill" if on else "location", theme.c("on_accent"), size=15))
        self.follow_btn.setProperty("primary", True)
        restyle(self.follow_btn)

    def _open_link(self):
        if self._link:
            QDesktopServices.openUrl(QUrl(self._link))

    # ---------- 데이터 ----------
    def set_aircraft(self, ac):
        new = ac.hex if ac else None
        changed = new != self.hex
        self.hex = new
        self._last_ac = ac
        if not ac:
            self._stack.setCurrentIndex(0)
            self._following = False
            self._emit_route()
            return
        self._stack.setCurrentIndex(1)
        if changed:
            self._route_cs = None
            self._route_info = None
            self._route_state = "노선 조회 중…"
            self._route_ok = None
            self._type_src = ""
            self._link = ""
            self.photo.set_text("사진 불러오는 중…")
            self.credit.setText("")
            for l in self.fields.values():
                l.setText("-")
            self.lookup.aircraft(ac.hex)
        if ac.flight and ac.flight != self._route_cs:
            self._route_cs = ac.flight
            self._route_info = None
            self._route_ok = None
            self._route_state = "노선 조회 중…"
            al = self.lookup.airline(ac.flight)
            self.fields["airline"].setText((al or {}).get("name") or "-")
            self.lookup.route(ac.flight)
        elif not ac.flight and changed:
            self._route_state = "편명 정보 없음"
        self._render_route()
        self.refresh(ac)

    def refresh(self, ac):
        if not ac or ac.hex != self.hex:
            return
        self._last_ac = ac
        emer = ac.emergency_text()
        self.title.setText(ac.label)
        self.title.setProperty("tone", "red" if emer else None)
        restyle(self.title)
        tags = []
        if emer:
            tags.append(f"<span style='color:{theme.c('red_text').name()}'>{emer}</span>")
        if ac.military:
            tags.append(f"<span style='color:{theme.c('orange_text').name()}'>군용기</span>")
        if ac.ground:
            tags.append(f"<span style='color:{theme.c('label2').name()}'>지상</span>")
        self.badges.setText("   ".join(tags))
        self.badges.setVisible(bool(tags))

        if ac.type or ac.desc:
            self.fields["type"].setText(f"{ac.type} {('(' + ac.desc + ')') if ac.desc else ''}".strip())
        if ac.reg:
            self.fields["reg"].setText(ac.reg)
        self.fields["hex"].setText(ac.hex.upper())
        self.fields["callsign"].setText(ac.flight or "-")
        if ac.ground:
            self.t_alt.set("지상", "", "")
        else:
            self.t_alt.set(_fmt(ac.alt), "ft", f"{ac.alt * 0.3048:,.0f} m" if ac.alt is not None else "")
        self.t_gs.set(_fmt(ac.gs), "kt", f"{ac.gs * 1.852:,.0f} km/h" if ac.gs is not None else "")
        self.t_trk.set(_fmt(ac.track, "°"), "", _compass(ac.track))
        if ac.vrate is None:
            self.fields["vrate"].setText("-")  # 모름. '수평'이라고 하면 측정한 것처럼 보임
        elif ac.vrate:
            arrow = "↑" if ac.vrate > 0 else "↓"
            self.fields["vrate"].setText(f"{arrow} {abs(ac.vrate):,.0f} ft/분")
        else:
            self.fields["vrate"].setText("수평")
        self.fields["squawk"].setText(ac.squawk or "-")
        self.fields["pos"].setText(f"{ac.lat:.4f}, {ac.lon:.4f}")
        self.fields["source"].setText(ac.source)
        if ac.type or ac.desc:
            self._type_src = ac.source
        self._update_sources()
        # 비행기가 움직이면 노선 위치 검사를 다시
        if self._route_info:
            ok = self._check_route()
            if ok != self._route_ok:
                self._route_ok = ok
                self._render_route()

    def _update_sources(self):
        ac = self._last_ac
        parts = [f"위치: {ac.source if ac else '-'}",
                 f"기종: {getattr(self, '_type_src', '') or '-'}",
                 "기체 등록: adsbdb",
                 "노선, 공항, 항공사: vradarserver standing-data (CC0)",
                 "도시 이름: 위키데이터 (CC0)"]
        self.sources_note.setText("데이터 출처\n" + "\n".join(parts))

    def _on_aircraft(self, hex_, info):
        if hex_ != self.hex:
            return
        url = None
        if info:
            self.fields["owner"].setText(info.get("registered_owner") or "-")
            if self.fields["reg"].text() in ("", "-") and info.get("registration"):
                self.fields["reg"].setText(info["registration"])
            if self.fields["type"].text() in ("", "-"):
                # OpenSky 등 기종이 빈 출처: adsbdb 값으로 채움
                t = info.get("icao_type") or ""
                name = f"{info.get('manufacturer', '')} {info.get('type', '')}".strip()
                self.fields["type"].setText(f"{t} ({name})" if t and name else (t or name or "-"))
                self._type_src = "adsbdb"
                self._update_sources()
            url = info.get("url_photo")
        self.lookup.photo_for(hex_, url)

    def _check_route(self):
        from .standing import plausible
        ac = self._last_ac
        info = self._route_info
        if not ac or not info:
            return None
        aps = [a if a and "latitude" in a else None for a in info.get("airports", [])]
        if any(a is None for a in aps):
            return None  # 공항 좌표가 없으면 판단 못 함
        return plausible(ac.lat, ac.lon, aps)

    def _on_route(self, cs, info):
        if cs != self._route_cs:
            return
        self._route_info = info
        self._route_state = "" if info else "노선 정보 없음"
        self._route_ok = self._check_route()
        if info and not self.fields["airline"].text().strip("-"):
            self.fields["airline"].setText((info.get("airline") or {}).get("name") or "-")
        self._render_route()

    def _emit_route(self):
        """위치가 확인된 노선만 지도에 대원 경로로 그리게 알림."""
        info = self._route_info
        pts = None
        if info and self._route_ok and self.hex:
            pts = [(a["latitude"], a["longitude"], a.get("iata_code") or a.get("icao_code") or "")
                   for a in info.get("airports", [])]
        if pts != getattr(self, "_last_route_pts", 0):
            self._last_route_pts = pts
            self.routeLine.emit(pts)

    def _render_route(self):
        self._emit_route()
        sec = theme.c("label2").name()
        info = self._route_info
        if not info:
            self.route.setText(f"<span style='color:{sec}'>{self._route_state}</span>" if self._route_state else "")
            self.route.setVisible(bool(self._route_state))
            return
        self.route.setVisible(True)
        o, d = info.get("origin") or {}, info.get("destination") or {}
        airline = (info.get("airline") or {}).get("name", "")

        ko = self.korean_names

        def code(a):
            return a.get("iata_code") or a.get("icao_code") or "?"

        def city(a):
            return html.escape(placenames.city(a, ko))

        big = f"font-size:{theme.pt('title3'):.1f}pt; font-weight:600"
        acc = theme.c("accent").name()
        stops = info.get("stops") or []
        via = (f"<div style='color:{sec}'>경유 {', '.join(code(a) + ' ' + city(a) for a in stops)}</div>"
               if stops else "")
        ok = self._route_ok
        if ok is False:
            status = (f"<span style='color:{theme.c('orange_text').name()}'>노선 확인 안 됨</span>"
                      f" (비행기 위치가 이 노선과 안 맞음)")
        elif ok is None:
            status = "예상 노선 (위치 검사 못 함)"
        else:
            status = "예상 노선 (위치 확인됨)"
        # 지명 언어 바꾸기: 지금 아닌 쪽을 링크로
        switch = (f"<a href='lang' style='color:{acc}; text-decoration:none'>"
                  f"{'English' if ko else '한국어'}</a>")
        self.route.setText(
            f"<table width='100%' cellspacing='0' cellpadding='0'><tr>"
            f"<td><span style='{big}'>{code(o)}</span><br><span style='color:{sec}'>{city(o)}</span></td>"
            f"<td align='center' valign='middle' style='color:{acc}; font-size:{theme.pt('title3'):.1f}pt'>"
            f"&nbsp;→&nbsp;</td>"
            f"<td align='right'><span style='{big}'>{code(d)}</span><br>"
            f"<span style='color:{sec}'>{city(d)}</span></td></tr></table>"
            f"{via}"
            f"<div style='color:{sec}; font-size:{theme.pt('footnote'):.1f}pt; margin-top:6px'>"
            f"{status}  ·  {switch}</div>")
        # 마우스를 올리면 공항 전체 이름 (한국어, 영어 둘 다)
        tips = []
        for a in [o, *stops, d]:
            ko_name, en_name = placenames.airport_name(a, True), a.get("name") or ""
            tips.append(f"{code(a)}  {ko_name}" + (f" ({en_name})" if en_name and en_name != ko_name else ""))
        self.route.setToolTip("\n→ ".join(tips))

    def _on_route_link(self, href):
        if href == "lang":
            self.set_korean_names(not self.korean_names)
            self.names_toggled.emit(self.korean_names)

    def set_korean_names(self, on: bool):
        if on != self.korean_names:
            self.korean_names = on
            self._render_route()

    def _on_photo(self, hex_, pix, credit, link):
        if hex_ != self.hex:
            return
        if pix is None:
            self.photo.set_text(credit or "사진 없음")
            self.credit.setText("")
            self._link = ""
            return
        self.photo.set_pixmap(pix)
        self.photo.setToolTip("클릭하면 원본 페이지를 열어요" if link else "")
        self.credit.setText(credit)
        self._link = link
