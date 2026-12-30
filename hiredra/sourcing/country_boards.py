"""The country boards follow the user's places (#92).

Five boards read one country each, in the form their site takes (checked on each site 2026-12-30):

- **Amazon:** the three-letter code (``IND``); **Himalayas:** the two-letter code (``IN``);
- **Apple:** the country's name and three-letter code (``germany-DEU``); India is ``india-INDC``;
- **YC:** one page per country (``/jobs/location/germany``) besides the remote pages, read by its one board
  (``providers/ycjobs.py``), and the regions YC discovery takes (``discover.yc_candidates``).

The Muse is not here: it answers every request with a challenge page (403), and a refusal is not worked around
(D4.3), so its board stays on India. With no Location setting, nothing changes: the countries are India.

``sync`` makes the Amazon, Apple and Himalayas boards match the countries when a crawl starts: a board for a country
the places name is added (or brought back), one for a country they no longer name is retired, and its history kept;
with no Location setting the boards are left as they are.
The three-letter codes are freehire's table (``tools/gen-metros/iso.go``, MIT), copied as data.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

ISO3 = {
    "AE": "ARE", "AF": "AFG", "AL": "ALB", "AM": "ARM", "AO": "AGO", "AR": "ARG", "AT": "AUT", "AU": "AUS",
    "AZ": "AZE", "BA": "BIH", "BB": "BRB", "BD": "BGD", "BE": "BEL", "BF": "BFA", "BG": "BGR", "BH": "BHR",
    "BI": "BDI", "BJ": "BEN", "BN": "BRN", "BO": "BOL", "BR": "BRA", "BS": "BHS", "BW": "BWA", "BY": "BLR",
    "BZ": "BLZ", "CA": "CAN", "CD": "COD", "CF": "CAF", "CG": "COG", "CH": "CHE", "CI": "CIV", "CL": "CHL",
    "CM": "CMR", "CN": "CHN", "CO": "COL", "CR": "CRI", "CU": "CUB", "CV": "CPV", "CW": "CUW", "CY": "CYP",
    "CZ": "CZE", "DE": "DEU", "DJ": "DJI", "DK": "DNK", "DO": "DOM", "DZ": "DZA", "EC": "ECU", "EE": "EST",
    "EG": "EGY", "EH": "ESH", "ER": "ERI", "ES": "ESP", "ET": "ETH", "FI": "FIN", "FJ": "FJI", "FR": "FRA",
    "GA": "GAB", "GB": "GBR", "GE": "GEO", "GF": "GUF", "GH": "GHA", "GM": "GMB", "GN": "GIN", "GP": "GLP",
    "GQ": "GNQ", "GR": "GRC", "GT": "GTM", "GW": "GNB", "GY": "GUY", "HK": "HKG", "HN": "HND", "HR": "HRV",
    "HT": "HTI", "HU": "HUN", "ID": "IDN", "IE": "IRL", "IL": "ISR", "IN": "IND", "IQ": "IRQ", "IR": "IRN",
    "IS": "ISL", "IT": "ITA", "JE": "JEY", "JM": "JAM", "JO": "JOR", "JP": "JPN", "KE": "KEN", "KG": "KGZ",
    "KH": "KHM", "KM": "COM", "KP": "PRK", "KR": "KOR", "KW": "KWT", "KZ": "KAZ", "LA": "LAO", "LB": "LBN",
    "LK": "LKA", "LR": "LBR", "LS": "LSO", "LT": "LTU", "LU": "LUX", "LV": "LVA", "LY": "LBY", "MA": "MAR",
    "MD": "MDA", "ME": "MNE", "MG": "MDG", "MK": "MKD", "ML": "MLI", "MM": "MMR", "MN": "MNG", "MO": "MAC",
    "MQ": "MTQ", "MR": "MRT", "MT": "MLT", "MU": "MUS", "MV": "MDV", "MW": "MWI", "MX": "MEX", "MY": "MYS",
    "MZ": "MOZ", "NA": "NAM", "NC": "NCL", "NE": "NER", "NG": "NGA", "NI": "NIC", "NL": "NLD", "NO": "NOR",
    "NP": "NPL", "NZ": "NZL", "OM": "OMN", "PA": "PAN", "PE": "PER", "PG": "PNG", "PH": "PHL", "PK": "PAK",
    "PL": "POL", "PR": "PRI", "PS": "PSE", "PT": "PRT", "PY": "PRY", "QA": "QAT", "RE": "REU", "RO": "ROU",
    "RS": "SRB", "RU": "RUS", "RW": "RWA", "SA": "SAU", "SB": "SLB", "SD": "SDN", "SE": "SWE", "SG": "SGP",
    "SI": "SVN", "SK": "SVK", "SL": "SLE", "SN": "SEN", "SO": "SOM", "SR": "SUR", "SS": "SSD", "ST": "STP",
    "SV": "SLV", "SY": "SYR", "SZ": "SWZ", "TD": "TCD", "TG": "TGO", "TH": "THA", "TJ": "TJK", "TL": "TLS",
    "TM": "TKM", "TN": "TUN", "TR": "TUR", "TT": "TTO", "TW": "TWN", "TZ": "TZA", "UA": "UKR", "UG": "UGA",
    "US": "USA", "UY": "URY", "UZ": "UZB", "VE": "VEN", "VN": "VNM", "YE": "YEM", "YT": "MYT", "ZA": "ZAF",
    "ZM": "ZMB", "ZW": "ZWE",
}  # fmt: skip

#: YC's region names that hold each country (its ``regions`` field): its own name, and the wider region.
YC_WIDER = {
    "America / Canada": {"US", "CA"},
    "South Asia": {"IN", "PK", "BD", "LK", "NP"},
    "Southeast Asia": {"SG", "ID", "MY", "TH", "VN", "PH"},
    "East Asia": {"CN", "JP", "KR", "HK", "TW"},
    "Oceania": {"AU", "NZ"},
}
YC_NAMES = {"US": "United States of America"}
YC_REMOTE = ("Remote", "Fully Remote", "Partly Remote")
SOURCE = "your places"

_TWO = re.compile(r"^[A-Z]{2}$")
_THREE = re.compile(r"^[A-Z]{3}$")
_APPLE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*-[A-Z0-9]+$")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def apple_board(name: str, code: str) -> str | None:
    if code == "IN":
        return "india-INDC"
    return f"{_slug(name)}-{ISO3[code]}" if code in ISO3 else None


#: provider -> (how a country is written, how to tell a country board of that provider, the company's name)
FORMS = {
    "amazon": (lambda name, code: ISO3.get(code), _THREE.match, "Amazon.com"),
    "apple": (apple_board, _APPLE.match, "Apple"),
    "himalayas": (lambda name, code: code, _TWO.match, None),
}


def boards(countries: Iterable[tuple[str, str]]) -> dict[str, list[str]]:
    """The board each provider reads for each (name, code), in order, each once."""
    out: dict[str, list[str]] = {p: [] for p in FORMS}
    for name, code in countries:
        for provider, (form, _, _) in FORMS.items():
            b = form(name, code)
            if b and b not in out[provider]:
                out[provider].append(b)
    return out


def yc_pages(names: Iterable[str]) -> tuple[str, ...]:
    """The YC listing pages: one per country, then the remote ones (``providers/ycjobs.py``)."""
    from hiredra.sourcing.providers.ycjobs import REMOTE_PAGES

    return (*(f"jobs/location/{_slug(n)}" for n in dict.fromkeys(names)), *REMOTE_PAGES)


def yc_regions(countries: Iterable[tuple[str, str]]) -> frozenset[str]:
    """The YC regions a company must be hiring in for YC discovery to look at it."""
    from hiredra.location import MACRO

    wider = {**YC_WIDER, "Europe": MACRO["Europe"], "Latin America": MACRO["Latam"],
             "Middle East and North Africa": MACRO["Mena"], "Africa": MACRO["Africa"]}  # fmt: skip
    out: set[str] = set(YC_REMOTE)
    for name, code in countries:
        out.add(YC_NAMES.get(code, name))
        out |= {r for r, codes in wider.items() if code in codes}
    return frozenset(out)


def countries() -> list[tuple[str, str]]:
    """(name, code) of every country the places name; India with no Location setting."""
    from hiredra import settings

    return [(n, c) for n in settings.location_countries() if (c := settings.country_code(n))]


def sync(conn, pairs: Iterable[tuple[str, str]] | None = None) -> dict[str, list[str]]:
    """Make the country boards match the countries (``countries()`` unless given). Returns what changed per
    provider, as ``"new IN"``, ``"re-enabled DE"``, ``"retired US"``. With no Location setting and no countries given,
    nothing is touched: the boards stay as they are."""
    from hiredra import settings
    from hiredra.storage import db

    if pairs is None and not settings.load_location().given:
        return {}
    want = boards(countries() if pairs is None else pairs)
    changed: dict[str, list[str]] = {}
    for provider, (_, is_country, company) in FORMS.items():
        rows = conn.execute(
            "SELECT board, status, status_reason FROM boards WHERE provider = %s AND region = ''", (provider,)
        ).fetchall()
        done = []
        for b in want[provider]:
            what = db.import_board(conn, provider=provider, board=b, name=company, provenance="curated",
                                   source_name=SOURCE)  # fmt: skip
            if what != "known":
                done.append(f"{what} {b}")
        for r in rows:
            if is_country(r["board"]) and r["board"] not in want[provider] and r["status"] in ("pending", "active"):
                db.import_board(conn, provider=provider, board=r["board"], name=company, provenance="curated",
                                source_name=SOURCE, enabled=False)  # fmt: skip
                done.append(f"retired {r['board']}")
        if done:
            changed[provider] = done
    return changed
