"""날씨 레이더 겹치기 (RainViewer 무료 API, 키 없음).

약관 (rainviewer.com/api.html, 2026-12 확인): 개인, 교육용 무료. 출처 "RainViewer" 표시 필수.
한도는 안 정해져 있지만 캐시하고 자주 부르지 말 것 → 목록은 10분마다, 타일은 메모리에 보관.
레이더 타일은 확대 7까지만 있음 → 더 확대하면 7 타일을 늘려서 씀."""
import json
import time
from collections import OrderedDict

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap

from .net import Net

LIST_URL = "https://api.rainviewer.com/public/weather-maps.json"
MAX_Z = 7
COLOR = 2          # Universal Blue (RainViewer 기본 색)
OPTIONS = "1_1"    # 부드럽게, 눈은 다른 색
REFRESH_SEC = 600
MAX_MEM = 300
MAX_PARALLEL = 4
ATTRIBUTION = "레이더: RainViewer"


class WeatherLayer(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.enabled = False
        self.host = ""
        self.path = ""        # 지금 보여 주는 레이더 장면
        self.frame_time = 0   # 그 장면 시각 (UTC 초)
        self.error = ""
        self.mem: OrderedDict = OrderedDict()
        self.pending: set = set()
        self.queue: list = []
        self.failed: dict = {}
        self._list_busy = False
        self._last_list = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(60_000)
        self.timer.timeout.connect(self._maybe_refresh)

    def set_enabled(self, on: bool):
        self.enabled = bool(on)
        if on:
            self.timer.start()
            self._maybe_refresh()
        else:
            self.timer.stop()
            self.queue.clear()
        self.changed.emit()

    def _maybe_refresh(self):
        if self.enabled and not self._list_busy and time.time() - self._last_list >= REFRESH_SEC - 1:
            self.refresh()

    def refresh(self):
        self._list_busy = True
        self._last_list = time.time()

        def done(status, data, err):
            self._list_busy = False
            if status != 200 or not data:
                self.error = f"레이더 목록 실패 ({status or err})"
                self._last_list = time.time() - REFRESH_SEC + 60  # 1분 뒤 다시
                self.changed.emit()
                return
            try:
                j = json.loads(bytes(data))
                past = j["radar"]["past"]
                host = j["host"]
                last = past[-1]
            except Exception as e:  # noqa: BLE001
                self.error = f"레이더 목록 읽기 실패: {e}"
                self.changed.emit()
                return
            self.error = ""
            if last["path"] != self.path:
                self.host, self.path, self.frame_time = host, last["path"], int(last["time"])
                self.queue.clear()
                # 옛 장면 타일은 버림
                for k in [k for k in self.mem if k[0] != self.path]:
                    del self.mem[k]
            self.changed.emit()

        Net.instance().get(LIST_URL, done, timeout_ms=15000)

    def age_min(self) -> int | None:
        if not self.frame_time:
            return None
        return max(0, int((time.time() - self.frame_time) // 60))

    def attribution(self) -> str:
        if not self.enabled:
            return ""
        if self.error and not self.path:
            return f"{ATTRIBUTION} (연결 안 됨)"
        a = self.age_min()
        return ATTRIBUTION + (f" {a}분 전" if a is not None else "")

    def get(self, z, x, y):
        if not self.path:
            return None
        key = (self.path, z, x, y)
        pix = self.mem.get(key)
        if pix is not None:
            self.mem.move_to_end(key)
        return pix

    def want(self, tiles: list):
        if not self.path:
            return
        now = time.time()
        self.queue = [(self.path, z, x, y) for (z, x, y) in tiles
                      if (self.path, z, x, y) not in self.pending and self.failed.get((self.path, z, x, y), 0) < now]
        self._pump()

    def _pump(self):
        while self.queue and len(self.pending) < MAX_PARALLEL:
            key = self.queue.pop(0)
            if key in self.mem or key in self.pending:
                continue
            self._start(key)

    def _start(self, key):
        path, z, x, y = key
        url = f"{self.host}{path}/256/{z}/{x}/{y}/{COLOR}/{OPTIONS}.png"
        self.pending.add(key)

        def done(status, data, err):
            self.pending.discard(key)
            if status == 200 and data:
                img = QImage()
                if img.loadFromData(bytes(data)):
                    self.mem[key] = QPixmap.fromImage(img)
                    self.mem.move_to_end(key)
                    while len(self.mem) > MAX_MEM:
                        self.mem.popitem(last=False)
                    self.changed.emit()
            else:
                self.failed[key] = time.time() + 60
            self._pump()

        Net.instance().get(url, done, timeout_ms=20000)
