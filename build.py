"""실행 파일 만들기. 만들 OS에서 직접 실행해야 함 (윈도우 → .exe, 맥 → .app, 리눅스 → 실행 파일).

    python build.py
결과: dist/ 폴더
"""
import os
import platform
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
NAME = "ADSB-Tracker"


def make_icons():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from adsb_tracker.mainwindow import make_icon
    pm = make_icon().pixmap(256, 256)
    os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
    png = os.path.join(ROOT, "build", "icon.png")
    ico = os.path.join(ROOT, "build", "icon.ico")
    pm.save(png, "PNG")
    pm.save(ico, "ICO")
    return png, ico


def main():
    sys.path.insert(0, ROOT)
    png, ico = make_icons()
    system = platform.system()
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
            "--name", NAME, os.path.join(ROOT, "main.py"),
            # Pretendard 폰트 같이 넣기 (SIL OFL이라 재배포 가능)
            "--add-data", os.path.join(ROOT, "adsb_tracker", "fonts") + os.pathsep + "adsb_tracker/fonts",
            # 공항 한국어 이름표 (위키데이터 CC0, tools/make_airport_ko.py 로 만듦)
            "--add-data", os.path.join(ROOT, "adsb_tracker", "data") + os.pathsep + "adsb_tracker/data"]
    # 안 쓰는 큰 Qt 모듈 빼서 용량 줄이기
    for mod in ("PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml", "PySide6.QtQuick",
                "PySide6.QtMultimedia", "PySide6.QtPdf", "PySide6.Qt3DCore", "PySide6.QtCharts",
                "PySide6.QtDataVisualization", "PySide6.QtOpenGL", "PySide6.QtSql", "tkinter"):
        args += ["--exclude-module", mod]
    if system == "Windows":
        args += ["--onefile", "--icon", ico]
    elif system == "Darwin":
        args += ["--osx-bundle-identifier", "local.adsbtracker"]  # .app 폴더로 만듦
        if os.path.exists(png):
            args += ["--icon", png]  # Pillow가 있으면 자동 변환
    else:
        args += ["--onefile"]
    args += sys.argv[1:]  # 예: python build.py --distpath dist_new (실행 중인 exe 가 있을 때)
    print(" ".join(args))
    subprocess.check_call(args, cwd=ROOT)
    out = sys.argv[sys.argv.index("--distpath") + 1] if "--distpath" in sys.argv[:-1] else "dist"
    print("\n완료:", os.path.join(ROOT, out))


if __name__ == "__main__":
    main()
