import os
import sys

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from adsb_tracker.fonts import DEFAULT_FAMILY, apply_font, load_bundled, system_point_size
from adsb_tracker.mainwindow import MainWindow, apply_scales
from adsb_tracker.theme import theme


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("ADSBTracker")
    app.setOrganizationName("ADSBTracker")
    # 글꼴: 기본 Pretendard (모든 OS 공통, 프로그램에 포함). 설정에서 바꾼 값이 있으면 그걸로
    system_point_size()
    load_bundled()
    sn = os.environ.get("ADSB_SETTINGS_NAME") or "ADSBTracker"  # 시험용: 실제 설정을 안 건드리게
    qs = QSettings(sn, sn)
    try:
        size = int(qs.value("font_size", 0))
    except (TypeError, ValueError):
        size = 0
    apply_font(app, qs.value("font_family", DEFAULT_FAMILY), size)
    apply_scales({k: qs.value(k) for k in ("scale_frame", "scale_content", "scale_map", "auto_grow")
                  if qs.value(k) is not None})
    # 색, 스타일: Apple HIG 기준 라이트/다크 (글꼴 크기에 맞춰 글자 크기 단계를 만들므로 글꼴 다음에)
    theme.setup(app, str(qs.value("theme", "system")))
    w = MainWindow()
    w.show()
    rc = app.exec()
    # 저장할 건 창 닫을 때(closeEvent) 다 저장함. 그 뒤 파이썬 마무리 단계에서 Qt 네트워크 객체 정리가
    # 윈도우에서 멈춰 프로세스가 안 끝나는 일이 있어서, 바로 끝냄
    # 창 모드 exe 에는 콘솔이 없어서 sys.stdout / stderr 가 None 임 → 있을 때만 비움
    for f in (sys.stdout, sys.stderr):
        if f is not None:
            try:
                f.flush()
            except Exception:
                pass
    os._exit(rc)


if __name__ == "__main__":
    main()
