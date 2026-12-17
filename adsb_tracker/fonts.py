"""폰트: 기본은 모든 OS에서 Pretendard (SIL OFL, 프로그램에 같이 들어 있음). 설정에서 바꿀 수 있음."""
import os
import sys

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

DEFAULT_FAMILY = "Pretendard"
_system_size: float | None = None


def font_dir() -> str:
    base = getattr(sys, "_MEIPASS", None)  # PyInstaller로 묶었을 때
    if base:
        return os.path.join(base, "adsb_tracker", "fonts")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")


def load_bundled() -> list[str]:
    families = set()
    d = font_dir()
    if os.path.isdir(d):
        for name in sorted(os.listdir(d)):
            if name.lower().endswith((".otf", ".ttf")):
                fid = QFontDatabase.addApplicationFont(os.path.join(d, name))
                if fid >= 0:
                    families.update(QFontDatabase.applicationFontFamilies(fid))
    return sorted(families)


def system_point_size() -> float:
    """OS 기본 글자 크기 (윈도우 9pt, 맥 13pt 정도)."""
    global _system_size
    if _system_size is None:
        _system_size = QApplication.font().pointSizeF() or 10.0
    return _system_size


# 본문 글자 크기(논리 픽셀). Apple 은 macOS 본문 13pt / iOS 17pt, 윈도우 Fluent 는 14px.
# 글자 단계(12/14/19/26)의 본문 14px 를 기본으로. 창이 넓으면 목록, 상세는 theme 에서 최대 15% 키움
DEFAULT_BODY_PX = 14


def default_point_size() -> float:
    """기본 본문 크기를 pt 로. 어느 OS 든 같은 15px 이 되게 논리 DPI 로 환산 (윈도우 96dpi → 11.25pt, 맥 72dpi → 15pt).
    예전엔 OS 기본(윈도우 9pt = 12px)을 그대로 써서 글자가 작았음."""
    scr = QApplication.primaryScreen()
    dpi = scr.logicalDotsPerInch() if scr else 96.0
    return round(DEFAULT_BODY_PX * 72.0 / (dpi or 96.0), 2)


def apply_font(app: QApplication, family: str, size: float = 0):
    """family가 없으면 Pretendard, size 0이면 기본 크기(15px)."""
    base = default_point_size()
    if not family or family not in QFontDatabase.families():
        family = DEFAULT_FAMILY
    f = QFont(family)
    f.setPointSizeF(size if size and size > 0 else base)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(f)
    return f
