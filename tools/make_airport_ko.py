"""공항 한국어 이름표 만들기 (개발할 때 한 번만 실행, 결과는 앱에 같이 들어감).

위키데이터(CC0)에서 IATA 코드가 있는 공항의 한국어 이름과, 그 공항이 있는 도시의 한국어 이름을 받아
adsb_tracker/data/airports_ko.json 에 저장. 앱은 실행 중에 이 파일만 읽음 (추가 호출 없음).

사용: python tools/make_airport_ko.py
"""
import json
import os
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "adsb_tracker", "data", "airports_ko.json")
ENDPOINT = "https://query.wikidata.org/sparql"

# 도시: '이 공항이 맡는 곳'(P931) → 없으면 '있는 행정구역'(P131)
QUERY = """
SELECT ?iata ?icao ?airportKo ?servedKo ?adminKo ?countryKo WHERE {
  ?a wdt:P238 ?iata .
  OPTIONAL { ?a wdt:P239 ?icao }
  OPTIONAL { ?a rdfs:label ?airportKo FILTER(LANG(?airportKo) = "ko") }
  OPTIONAL { ?a wdt:P931 ?served . ?served rdfs:label ?servedKo FILTER(LANG(?servedKo) = "ko") }
  OPTIONAL { ?a wdt:P131 ?admin . ?admin rdfs:label ?adminKo FILTER(LANG(?adminKo) = "ko") }
  OPTIONAL { ?a wdt:P17 ?country . ?country rdfs:label ?countryKo FILTER(LANG(?countryKo) = "ko") }
}
"""


# 위키데이터 도시가 행정구역이라 어색한 큰 공항만 직접 고침
OVERRIDES = {"TPE": "타이베이", "TSA": "타이베이", "MNL": "마닐라", "CEB": "세부", "DPS": "발리", "FRA": "프랑크푸르트",
             "NRT": "도쿄", "HND": "도쿄", "KIX": "오사카", "ITM": "오사카", "PVG": "상하이", "SHA": "상하이",
             "PEK": "베이징", "PKX": "베이징", "CTS": "삿포로", "SGN": "호찌민", "HAN": "하노이", "DAD": "다낭"}


def clean_city(name: str) -> str:
    """'서울특별시' → '서울', '오사카시' → '오사카', '콜로라도주' → '콜로라도'."""
    for suf in ("특별자치시", "특별자치도", "특별시", "광역시"):
        if name.endswith(suf):
            return name[: -len(suf)]
    if name == "도쿄도":
        return "도쿄"
    if len(name) >= 3 and name[-1] in "시주" and " " not in name[-2:]:
        return name[:-1]
    return name


def main():
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": QUERY, "format": "json"})
    req = urllib.request.Request(url, headers={"User-Agent": "ADSBTracker-datagen/1.0",
                                               "Accept": "application/sparql-results+json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        rows = json.load(r)["results"]["bindings"]

    def v(row, k):
        return row[k]["value"].strip() if k in row else ""

    out = {}
    for row in rows:
        iata, icao = v(row, "iata").upper(), v(row, "icao").upper()
        if len(iata) != 3:
            continue
        e = out.setdefault(iata, {"icao": icao, "airport": "", "city": "", "admin": "", "country": ""})
        e["icao"] = e["icao"] or icao
        for key, col in (("airport", "airportKo"), ("city", "servedKo"), ("admin", "adminKo"), ("country", "countryKo")):
            val = v(row, col)
            # 여러 값이면 짧은 쪽 (보통 '서울특별시'보다 '서울' 같은 일반 이름)
            if val and (not e[key] or len(val) < len(e[key])):
                e[key] = val
    table = {}
    for iata, e in out.items():
        city = OVERRIDES.get(iata) or clean_city(e["city"] or e["admin"])
        if not (city or e["airport"]):
            continue
        rec = {"c": city, "a": e["airport"], "n": e["country"]}
        table[iata] = rec
        if e["icao"]:
            table.setdefault(e["icao"], rec)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(table, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    print(f"공항 {len(out)}개 중 한국어 있는 것 {sum(1 for k in table if len(k) == 3)}개 → {OUT} "
          f"({os.path.getsize(OUT) // 1024} KB)")


if __name__ == "__main__":
    main()
