"""지도 타일 내려받기와 캐시 (메모리 + 디스크)."""
import os
import time
import zlib
from collections import OrderedDict

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

from .net import Net

OSM_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
OSM_ATTR = "© OpenStreetMap contributors"
# (이름, URL, 저작권 표시, 가공 방법: None / "dark" / "soft")
#  키 없이 쓸 수 있는 건 OSM 공식 타일뿐이라(CARTO 등은 이제 키 필요) 다크, 옅은 지도는 OSM 타일을 직접 가공해서 만듦
TILE_STYLES = {
    "auto": ("자동 (화면 모드에 맞춤)", OSM_URL, OSM_ATTR, None),
    "osm_light": ("라이트 (옅은 OSM)", OSM_URL, OSM_ATTR, "soft"),
    "osm_dark": ("다크 (OSM 흑백 반전)", OSM_URL, OSM_ATTR, "dark"),
    "osm": ("OpenStreetMap 기본", OSM_URL, OSM_ATTR, None),
    "custom": ("사용자 지정 URL", "", "사용자 지정 지도", None),
}
DEFAULT_STYLE = "auto"
MAX_MEM = 800
MAX_PARALLEL = 4          # OSM 타일 서버 배려
DISK_MAX_AGE = 30 * 86400


def darken(img: QImage) -> QImage:
    """밝은 지도 → 어두운 레이더풍 지도 (흑백, 반전, 푸른 톤)."""
    g = img.convertToFormat(QImage.Format.Format_Grayscale8)
    g.invertPixels()
    out = g.convertToFormat(QImage.Format.Format_RGB32)
    p = QPainter(out)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
    p.fillRect(out.rect(), QColor(165, 190, 225))
    p.end()
    return out


def soften(img: QImage) -> QImage:
    """OSM 기본 지도 → Apple 지도 느낌의 차분한 밝은 지도 (채도를 줄이고 살짝 밝게)."""
    src = img.convertToFormat(QImage.Format.Format_RGB32)
    gray = src.convertToFormat(QImage.Format.Format_Grayscale8).convertToFormat(QImage.Format.Format_RGB32)
    out = QImage(gray)
    p = QPainter(out)
    p.setOpacity(0.45)  # 원래 색 45% + 흑백 55%
    p.drawImage(0, 0, src)
    p.setOpacity(0.22)  # 전체를 살짝 밝게
    p.fillRect(out.rect(), QColor(250, 250, 248))
    p.end()
    return out


class TileManager(QObject):
    tileReady = Signal()

    def __init__(self, cache_dir: str, parent=None):
        super().__init__(parent)
        self.cache_dir = cache_dir
        self.setting = DEFAULT_STYLE   # 설정에 저장된 값 ("auto" 가능)
        self.dark_mode = True
        self.style = "osm_dark"        # 실제로 받는 타일 종류 (캐시 키)
        self.mem: OrderedDict = OrderedDict()
        self.pending: set = set()
        self.queue: list = []
        self.failed: dict = {}
        self.custom_url = ""

    def set_style(self, style: str, custom_url: str = ""):
        if style not in TILE_STYLES:
            style = DEFAULT_STYLE
        if style == "custom" and "{z}" not in custom_url:
            style = DEFAULT_STYLE
        if custom_url != self.custom_url:
            # 사용자 URL이 바뀌면 이전 사용자 타일은 메모리에서 버림
            for k in [k for k in self.mem if k[0] == "custom"]:
                del self.mem[k]
            self.custom_url = custom_url
            self.style = ""  # 강제로 다시 그리기
        self.setting = style
        self._resolve()

    def set_dark(self, dark: bool):
        """화면 모드가 바뀌면 "자동" 지도도 따라 바뀜."""
        self.dark_mode = dark
        self._resolve()

    def _resolve(self):
        st = self.setting
        if st == "auto":
            st = "osm_dark" if self.dark_mode else "osm_light"
        if st != self.style:
            self.style = st
            self.queue.clear()
            self.tileReady.emit()

    @property
    def attribution(self) -> str:
        return TILE_STYLES[self.style][2]

    def _path(self, key):
        st, z, x, y = key
        if st == "custom":
            # URL마다 다른 폴더
            st = "custom_" + format(zlib.crc32(self.custom_url.encode()), "08x")
        return os.path.join(self.cache_dir, st, str(z), str(x), f"{y}.png")

    def get(self, z, x, y, allow_disk=True):
        """메모리나 디스크에 있으면 바로 돌려주고, 없으면 None."""
        key = (self.style, z, x, y)
        pix = self.mem.get(key)
        if pix is not None:
            self.mem.move_to_end(key)
            return pix
        if not allow_disk:
            return None
        p = self._path(key)
        try:
            if os.path.exists(p) and time.time() - os.path.getmtime(p) < DISK_MAX_AGE:
                pix = QPixmap(p)
                if not pix.isNull():
                    self._remember(key, pix)
                    return pix
        except OSError:
            pass
        return None

    def want(self, tiles: list):
        """지금 화면에 필요한데 없는 타일들. 이전 대기열은 버림 (빨리 움직일 때 쓸데없는 다운로드 방지)."""
        now = time.time()
        self.queue = [(self.style, z, x, y) for (z, x, y) in tiles
                      if (self.style, z, x, y) not in self.pending
                      and self.failed.get((self.style, z, x, y), 0) < now]
        self._pump()

    def _remember(self, key, pix):
        self.mem[key] = pix
        self.mem.move_to_end(key)
        while len(self.mem) > MAX_MEM:
            self.mem.popitem(last=False)

    def _pump(self):
        while self.queue and len(self.pending) < MAX_PARALLEL:
            key = self.queue.pop(0)
            if key in self.mem or key in self.pending:
                continue
            self._start(key)

    def _start(self, key):
        st, z, x, y = key
        _, url, _, process = TILE_STYLES[st]
        if st == "custom":
            url = self.custom_url
        s = "abc"[(x + y) % 3]
        url = url.replace("{s}", s).replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
        self.pending.add(key)

        def done(status, data, err):
            self.pending.discard(key)
            if status == 200 and data:
                img = QImage()
                if img.loadFromData(data):
                    if process == "dark":
                        img = darken(img)
                    elif process == "soft":
                        img = soften(img)
                    pix = QPixmap.fromImage(img)
                    self._remember(key, pix)
                    p = self._path(key)
                    try:
                        os.makedirs(os.path.dirname(p), exist_ok=True)
                        if process:
                            img.save(p, "PNG")
                        else:
                            with open(p, "wb") as f:
                                f.write(data)
                    except OSError:
                        pass
                    self.tileReady.emit()
            else:
                self.failed[key] = time.time() + 30
            self._pump()

        Net.instance().get(url, done, timeout_ms=20000)
