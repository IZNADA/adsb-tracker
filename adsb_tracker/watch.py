"""관심 목록: 편명/등록번호/기종/ICAO 코드 패턴에 맞는 비행기가 받아 온 데이터에 처음 나타나면 알림.
추가 API 호출 없음 (이미 받은 데이터만 봄). 같은 비행기는 30분 동안 다시 안 알림."""
import fnmatch
import time

REALERT_SEC = 30 * 60


def parse(text: str) -> list[str]:
    """'KAL*, HL8*, A388, 71be12' → 대문자 패턴 목록. *, ? 와일드카드. * 없으면 앞부분 일치."""
    return [p.strip().upper() for p in (text or "").replace(";", ",").replace("\n", ",").split(",") if p.strip()]


def matches(ac, patterns) -> str | None:
    """맞으면 맞은 패턴, 아니면 None."""
    fields = [(ac.flight or "").upper(), (ac.reg or "").upper().replace("-", ""), (ac.reg or "").upper(),
              (ac.type or "").upper()]
    hx = (ac.hex or "").upper()
    for p in patterns:
        wild = any(c in p for c in "*?")
        pat = p if wild else p + "*"
        if any(f and fnmatch.fnmatchcase(f, pat) for f in fields):
            return p
        # ICAO 코드는 정확히 같거나 * ? 를 직접 쓸 때만 (A388 이 미국기 코드 A388xx 에 걸리지 않게)
        if hx and (fnmatch.fnmatchcase(hx, p) if wild else hx == p):
            return p
    return None


class Watcher:
    def __init__(self):
        self.patterns: list[str] = []
        self._last: dict[str, float] = {}

    def check(self, aircraft, now=None) -> list:
        """[(ac, 패턴)] 이번에 새로 알릴 것."""
        if not self.patterns:
            return []
        now = now or time.time()
        out = []
        for ac in aircraft:
            p = matches(ac, self.patterns)
            if p and now - self._last.get(ac.hex, 0) > REALERT_SEC:
                self._last[ac.hex] = now
                out.append((ac, p))
        if len(self._last) > 5000:
            self._last = {h: t for h, t in self._last.items() if now - t < REALERT_SEC}
        return out
