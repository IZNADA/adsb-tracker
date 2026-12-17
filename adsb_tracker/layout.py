"""창 크기에 따른 배치 계산 (화면 그리기와 분리한 순수 계산이라 시험하기 쉬움).

기준은 모니터 해상도가 아니라 지금 창의 논리 크기(화면 배율 적용 뒤)다.
- 가로: 몇 칸을 띄울지. 구글 창 크기 등급(840 / 1600)에 2560 하나를 더함
    narrow  840 미만     지도만 (목록은 서랍, 상세는 지도 위 카드)
    normal  840 ~ 1600   목록 + 지도 (상세는 지도 위 카드)
    wide    1600 ~ 2560  목록 + 지도 + 상세 3칸
    xwide   2560 이상    3칸, 패널 넓게, 목록에 기종/거리 칸 추가
    ultra   가로 3800 이상이고 가로/세로 3 이상 (32:9): 3칸 + 통계 패널
  늘어날 때와 줄어들 때 기준을 100 다르게 해서 경계에서 깜빡이지 않게 함
- 세로: 목록 밀도만. 480 미만 촘촘, 900 이상 여유 (구글 세로 등급)
"""
UP = {"normal": 840, "wide": 1600, "xwide": 2560}
DOWN = {"normal": 740, "wide": 1500, "xwide": 2460}
ORDER = ["narrow", "normal", "wide", "xwide"]
H_COMPACT, H_RELAXED = 480, 900

LAYOUTS = [("auto", "자동 (창 크기 따라)"), ("map", "지도만"), ("two", "목록 + 지도"), ("three", "3칸")]
DENSITIES = [("auto", "자동 (창 높이 따라)"), ("compact", "촘촘"), ("normal", "보통"), ("relaxed", "여유")]
NAMES = {"narrow": "지도만", "normal": "목록 + 지도", "wide": "3칸", "xwide": "3칸 (넓게)", "ultra": "3칸 + 통계"}


def is_ultra(w: float, h: float) -> bool:
    return w >= 3800 and h > 0 and w / h >= 3


def pick_tier(w: float, h: float, prev: str | None = None) -> str:
    """자동 배치 단계. prev(지난번 결과)를 주면 줄어들 때 100 늦게 바뀜."""
    if is_ultra(w, h):
        return "ultra"
    if prev not in ORDER:
        return "xwide" if w >= UP["xwide"] else "wide" if w >= UP["wide"] else "normal" if w >= UP["normal"] else "narrow"
    i = ORDER.index(prev)
    while i < 3 and w >= UP[ORDER[i + 1]]:
        i += 1
    while i > 0 and w < DOWN[ORDER[i]]:
        i -= 1
    return ORDER[i]


def apply_choice(auto: str, choice: str, w: float) -> str:
    """사용자가 메뉴에서 고른 배치(map/two/three)가 있으면 그걸로."""
    if choice == "map":
        return "narrow"
    if choice == "two":
        return "normal"
    if choice == "three":
        return "ultra" if auto == "ultra" else "xwide" if w >= UP["xwide"] else "wide"
    return auto


def pick_density(h: float, choice: str = "auto") -> str:
    if choice in ("compact", "normal", "relaxed"):
        return choice
    return "compact" if h < H_COMPACT else "relaxed" if h >= H_RELAXED else "normal"


def content_grow(w: float) -> float:
    """창이 넓으면 목록, 상세 글자를 조금 키움: 가로 1400 → 1.0, 2560 → 1.15 (그 위는 그대로)."""
    t = min(1.0, max(0.0, (w - 1400) / (2560 - 1400)))
    return 1.0 + 0.15 * t


def clamp(v, lo, hi):
    return min(hi, max(lo, v))


def panel_widths(w: float, tier: str, side_on: bool, insp_on: bool, side_user=None, insp_user=None,
                 grow: float = 1.0) -> tuple[int, int, int]:
    """(목록 너비, 상세 너비, 통계 너비). 창 너비 비례 + 최소/최대.
    목록 19% (340~540), 상세 21% (380~560). 글자 배율(grow)이 1보다 크면 같이 넓힘.
    사용자가 경계선을 끌어 정한 너비가 있으면 그걸 씀. 지도는 창 너비 40% 이상 남김."""
    g = max(1.0, grow)
    side = float(side_user) if side_user else clamp(w * 0.19, 340, 540) * g
    insp = float(insp_user) if insp_user else clamp(w * 0.21, 380, 560) * g
    stats = clamp(w * 0.07, 280, 360) if tier == "ultra" else 0
    if tier == "ultra" and not insp_user:
        insp *= 2  # 상세를 좌우 2단으로
    if tier == "normal" or tier == "narrow":
        insp = min(insp, 420)  # 지도 위 카드
    side_docked = side_on and tier != "narrow"
    insp_docked = insp_on and tier in ("wide", "xwide", "ultra")
    room = w * 0.6 - stats
    both = (side if side_docked else 0) + (insp if insp_docked else 0)
    if both > room > 0:
        k = room / both
        side *= k
        if insp_docked:
            insp *= k
    return int(side), int(insp), int(stats)


def list_columns(side_w: float, content_scale: float = 1.0) -> bool:
    """목록이 충분히 넓으면 기종, 거리 칸을 따로 (글자가 커지면 기준도 같이 커짐)."""
    return side_w >= 440 * max(1.0, content_scale)
