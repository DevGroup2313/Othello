"""Make v2/stage1/countries.json: news outlets' own sites and the country Wikidata (CC0) records for each.

    python packaging/make_countries.py WORK_FOLDER

One question for each kind of outlet, asked of QLever, the University of Freiburg's public copy of Wikidata
(https://qlever.dev/wikidata), and as long a wait as it asks for when it is busy. The answers are kept in WORK_FOLDER, so
a run that was stopped goes on from there. Run it again now and then: outlets and their sites change.
"""

from __future__ import annotations

import csv
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

OUT = Path(__file__).resolve().parent.parent / "v2" / "stage1" / "countries.json"
API = "https://qlever.dev/api/wikidata"
# newspaper, daily, weekly, news website, online newspaper, news agency, news media, public broadcaster, broadcaster, news magazine,
# television channel, station and network, radio station and network, magazine
KINDS = ("Q11032 Q1110794 Q2305295 Q17232649 Q1153191 Q192283 Q1193236 Q1126006 Q15265344 Q1684600 "
         "Q2001305 Q1616075 Q1254874 Q14350 Q1332364 Q41298").split()
ASK = """PREFIX wd: <http://www.wikidata.org/entity/> PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?i ?w ?in ?from WHERE { ?i wdt:P31 wd:%s ; wdt:P856 ?w .
 OPTIONAL { ?i wdt:P17 ?c . ?c rdfs:label ?in . FILTER(LANG(?in) = "en") }
 OPTIONAL { ?i wdt:P495 ?o . ?o rdfs:label ?from . FILTER(LANG(?from) = "en") }
 MINUS { ?i wdt:P576 ?ended } }"""
# sites many publishers share: an address there says nothing about a country
SHARED = set("""facebook.com twitter.com x.com instagram.com youtube.com youtu.be tiktok.com blogspot.com wordpress.com tumblr.com medium.com substack.com
 weebly.com wixsite.com google.com issuu.com linktr.ee t.me telegram.me vk.com ok.ru archive.org web.archive.org wikipedia.org yahoo.com msn.com
 apple.com tunein.com iheart.com radio.net livejournal.com typepad.com github.io pressreader.com press.net free.fr geocities.com angelfire.com
 tripod.com squarespace.com webs.com jimdo.com weibo.com qq.com sina.com.cn sohu.com 163.com naver.com daum.net""".split())
# countries and territories of today (after ISO 3166-1); Wikidata also names states that no longer exist, which are left out
NOW = set("""Afghanistan; Albania; Algeria; American Samoa; Andorra; Angola; Anguilla; Antigua and Barbuda; Argentina; Armenia; Aruba; Australia; Austria;
Azerbaijan; Bahrain; Bangladesh; Barbados; Belarus; Belgium; Belize; Benin; Bermuda; Bhutan; Bolivia; Bosnia and Herzegovina; Botswana; Brazil;
British Virgin Islands; Brunei; Bulgaria; Burkina Faso; Burundi; Cambodia; Cameroon; Canada; Cape Verde; Caribbean Netherlands; Cayman Islands;
Central African Republic; Chad; Chile; China; Christmas Island; Colombia; Comoros; Cook Islands; Costa Rica; Croatia; Cuba; Curaçao; Cyprus; Czech
Republic; Democratic Republic of the Congo; Denmark; Djibouti; Dominica; Dominican Republic; East Timor; Ecuador; Egypt; El Salvador; Equatorial
Guinea; Eritrea; Estonia; Eswatini; Ethiopia; European Union; Falkland Islands; Faroe Islands; Federated States of Micronesia; Fiji; Finland; France;
French Guiana; French Polynesia; Gabon; Georgia; Germany; Ghana; Gibraltar; Greece; Greenland; Grenada; Guadeloupe; Guam; Guatemala; Guernsey; Guinea;
Guinea-Bissau; Guyana; Haiti; Honduras; Hong Kong; Hungary; Iceland; India; Indonesia; Iran; Iraq; Ireland; Isle of Man; Israel; Italy; Ivory Coast;
Jamaica; Japan; Jersey; Jordan; Kazakhstan; Kenya; Kiribati; Kosovo; Kuwait; Kyrgyzstan; Laos; Latvia; Lebanon; Lesotho; Liberia; Libya;
Liechtenstein; Lithuania; Luxembourg; Macau; Madagascar; Malawi; Malaysia; Maldives; Mali; Malta; Marshall Islands; Martinique; Mauritania; Mauritius;
Mayotte; Mexico; Moldova; Monaco; Mongolia; Montenegro; Montserrat; Morocco; Mozambique; Myanmar; Namibia; Nauru; Nepal; Netherlands; New Caledonia;
New Zealand; Nicaragua; Niger; Nigeria; Niue; Norfolk Island; North Korea; North Macedonia; Northern Mariana Islands; Norway; Oman; Pakistan; Palau;
Palestine; Panama; Papua New Guinea; Paraguay; Peru; Philippines; Pitcairn; Poland; Portugal; Puerto Rico; Qatar; Republic of the Congo; Romania;
Russia; Rwanda; Réunion; Saint Barthélemy; Saint Helena; Saint Kitts and Nevis; Saint Lucia; Saint Martin; Saint Pierre and Miquelon; Saint Vincent
and the Grenadines; Samoa; San Marino; Saudi Arabia; Senegal; Serbia; Seychelles; Sierra Leone; Singapore; Sint Maarten; Slovakia; Slovenia; Solomon
Islands; Somalia; South Africa; South Korea; South Sudan; Spain; Sri Lanka; Sudan; Suriname; Sweden; Switzerland; Syria; São Tomé and Príncipe;
Taiwan; Tajikistan; Tanzania; Thailand; The Bahamas; The Gambia; Togo; Tokelau; Tonga; Trinidad and Tobago; Tunisia; Turkey; Turkmenistan; Turks and
Caicos Islands; Tuvalu; Uganda; Ukraine; United Arab Emirates; United Kingdom; United States; United States Virgin Islands; Uruguay; Uzbekistan;
Vanuatu; Vatican City; Venezuela; Vietnam; Wallis and Futuna; Western Sahara; Yemen; Zambia; Zimbabwe; Åland""".replace("\n", " ").split("; "))
TWO = re.compile(r"^(co|com|org|gov|ac|net|edu|gob|gouv|or|go|ne|info|biz)\.[a-z]{2}$")


def ask(c: httpx.Client, kind: str) -> list[list[str]]:
    while True:
        try:
            r = c.post(API, data={"query": ASK % kind})
        except httpx.HTTPError as e:
            print(type(e).__name__, flush=True)
            time.sleep(30)
            continue
        if r.status_code == 200:
            time.sleep(5)
            return list(csv.reader(r.text.splitlines()))[1:]
        wait = int(r.headers.get("retry-after") or 60)
        print("HTTP", r.status_code, "waiting", wait, r.text[:200] if r.status_code != 429 else "", flush=True)
        time.sleep(wait + 5)


def site(url: str) -> str | None:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    path = urlsplit(url).path.strip("/")
    if host.count(".") < 1 or TWO.match(host) or any(host == s or host.endswith("." + s) for s in SHARED) or "~" in path:
        return None
    return host


def main(work: Path) -> int:
    work.mkdir(parents=True, exist_ok=True)
    rows: list[list[str]] = []
    with httpx.Client(headers={"User-Agent": "OthelloCountryTable/3 (which country a news outlet is from; one request at a time)",
                               "Accept": "text/csv"}, timeout=120) as c:
        for kind in KINDS:
            kept = work / f"{kind}.json"
            if not kept.exists():
                kept.write_text(json.dumps(ask(c, kind)))
            got = json.loads(kept.read_text())
            print(kind, len(got), flush=True)
            rows += got
    make(rows)
    return 0


# well-known outlets whose own site Wikidata did not give with a country on 25 December 2026; written by hand, and said to be
ADDED = {"foxnews.com": "United States", "bbci.co.uk": "United Kingdom", "skynews.com": "United Kingdom",
         "channelnewsasia.com": "Singapore", "rediff.com": "India"}


def make(rows: list[list[str]]) -> None:
    same = {"People's Republic of China": "China", "mainland China": "China", "United States of America": "United States", "Czechia": "Czech Republic",
            "Kingdom of the Netherlands": "Netherlands", "Kingdom of Denmark": "Denmark", "Republic of Ireland": "Ireland", "State of Palestine": "Palestine",
            "England": "United Kingdom", "Scotland": "United Kingdom", "Wales": "United Kingdom", "Northern Ireland": "United Kingdom", "Macao": "Macau"}
    outlets: dict[str, tuple[set, dict, dict]] = {}
    for item, url, within, origin in rows:
        sites, now, first = outlets.setdefault(item, (set(), {}, {}))
        if site(url):
            sites.add(site(url))
        for name, where in ((within, now), (origin, first)):
            if same.get(name, name) in NOW:
                where[same.get(name, name)] = 1
    found: dict[str, dict[str, int]] = {}
    for sites, now, first in outlets.values():
        names = sorted(now or first)
        for place in ("Hong Kong", "Macau"):                    # recorded under China, and also as coming from there: the nearer is shown
            if names == ["China"] and (place in first or any(s.endswith({"Hong Kong": ".hk", "Macau": ".mo"}[place]) for s in sites)):
                names = [place]
        if not names or len(names) > 3:
            continue
        for s in sites:
            place = found.setdefault(s, {})
            place[" and ".join(names)] = place.get(" and ".join(names), 0) + 1
    out: dict[str, list[str]] = {}
    unclear = 0
    for s, said in found.items():
        best = sorted(said.items(), key=lambda kv: -kv[1])
        if len(best) > 1 and best[0][1] < 2 * best[1][1]:       # outlets of several countries share the site: not said
            unclear += 1
            continue
        out.setdefault(best[0][0], []).append(s)
    data = {"from": "Wikidata, https://www.wikidata.org/ (CC0), through QLever, read on " + time.strftime("%Y-%m-%d"),
            "added by hand": ADDED,
            "countries": {k: sorted(v) for k, v in sorted(out.items())}}
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=0).replace('",\n"', '","') + "\n", encoding="utf-8")
    print("sites", sum(map(len, out.values())), "countries", len(out), "left out as unclear", unclear, "bytes", OUT.stat().st_size, flush=True)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
