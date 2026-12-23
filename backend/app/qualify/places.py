"""One reader for places: a town lies in a district, a district in a state. Used for the place a condition asks an office at and for the
addresses on the bidder's papers, each with its kind (registered, principal, additional, other), so that a branch elsewhere is an office
there but never the registered office."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .patterns import STATE_CODES, STATES

# district: its towns beside the one of the same name, by state (district seats and the towns tenders name)
_DISTRICTS: dict[str, str] = {
    "Maharashtra": "Mumbai City=Mumbai; Mumbai Suburban=Mumbai,Andheri,Bandra; Thane=Thane,Navi Mumbai,Kalyan,Dombivli,Bhiwandi,Ulhasnagar,Mira Bhayandar; Palghar=Palghar,Vasai,Virar; Raigad=Alibag,Panvel; "
                   "Pune=Pune,Pimpri,Chinchwad,Pimpri-Chinchwad,Baramati,Hinjawadi; Nagpur=Nagpur,Butibori,Kamptee; Nashik=Nashik,Malegaon; Chhatrapati Sambhajinagar=Aurangabad,Chhatrapati Sambhajinagar; Solapur; Kolhapur=Kolhapur,Ichalkaranji; "
                   "Sangli=Sangli,Miraj; Satara; Ahmednagar=Ahmednagar,Ahilyanagar,Shirdi; Amravati; Akola; Buldhana; Washim; Yavatmal; Wardha; Chandrapur; Gadchiroli; Gondia; Bhandara; Jalgaon=Jalgaon,Bhusawal; Dhule; Nandurbar; Jalna; Beed; Parbhani; "
                   "Hingoli; Nanded; Latur; Dharashiv=Osmanabad,Dharashiv; Ratnagiri; Sindhudurg",
    "Karnataka": "Bengaluru Urban=Bengaluru; Mysuru; Belagavi; Dharwad=Dharwad,Hubballi; Kalaburagi; Ballari; Dakshina Kannada=Mangaluru; Udupi=Udupi,Manipal; Shivamogga; Tumakuru; Davanagere; Vijayapura; Bidar; Raichur; Hassan; Mandya; Koppal",
    "Kerala": "Thiruvananthapuram; Ernakulam=Kochi,Ernakulam,Kakkanad; Kozhikode; Thrissur; Kollam; Palakkad; Kannur; Kottayam; Alappuzha; Malappuram=Malappuram,Nilambur; Kasaragod; Pathanamthitta; Idukki; Wayanad",
    "Tamil Nadu": "Chennai; Coimbatore; Madurai; Tiruchirappalli; Salem; Tirunelveli; Erode; Vellore; Thoothukudi; Kanchipuram; Tiruppur; Krishnagiri=Krishnagiri,Hosur; Thanjavur",
    "Telangana": "Hyderabad=Hyderabad,Secunderabad; Ranga Reddy=Gachibowli; Warangal; Karimnagar; Nizamabad; Khammam",
    "Andhra Pradesh": "Visakhapatnam; NTR=Vijayawada; Guntur=Guntur,Amaravati,Mangalagiri; Tirupati; Kurnool; Nellore; Anantapur; Kakinada; East Godavari=Rajahmundry; Eluru",
    "Gujarat": "Ahmedabad; Gandhinagar; Surat; Vadodara; Rajkot; Bhavnagar; Jamnagar; Kutch=Bhuj,Gandhidham; Anand; Bharuch; Valsad=Valsad,Vapi; Junagadh; Mehsana", "Goa": "North Goa=Panaji,Mapusa,Porvorim; South Goa=Margao,Vasco da Gama",
    "Rajasthan": "Jaipur; Jodhpur; Udaipur; Kota; Ajmer; Bikaner; Alwar=Alwar,Bhiwadi; Bhilwara; Sikar", "Madhya Pradesh": "Bhopal; Indore; Gwalior; Jabalpur; Ujjain; Sagar; Rewa; Satna; Dewas",
    "Chhattisgarh": "Raipur=Raipur,Nava Raipur; Durg=Durg,Bhilai; Bilaspur; Korba; Bastar=Jagdalpur", "Delhi": "New Delhi=New Delhi,Delhi", "Haryana": "Gurugram; Faridabad; Panchkula; Karnal; Panipat; Ambala; Hisar; Sonipat; Rohtak",
    "Uttar Pradesh": "Lucknow; Kanpur Nagar=Kanpur; Gautam Buddha Nagar=Noida,Greater Noida; Ghaziabad; Varanasi; Prayagraj; Agra; Meerut; Bareilly; Gorakhpur; Aligarh; Moradabad; Jhansi", "Uttarakhand": "Dehradun; Haridwar=Haridwar,Roorkee; Nainital=Nainital,Haldwani",
    "Punjab": "Ludhiana; Amritsar; Jalandhar; Sahibzada Ajit Singh Nagar=Mohali; Patiala; Bathinda", "Chandigarh": "Chandigarh", "Himachal Pradesh": "Shimla; Kangra=Dharamshala; Mandi; Solan", "Jammu and Kashmir": "Jammu; Srinagar", "Ladakh": "Leh",
    "Bihar": "Patna; Gaya; Muzaffarpur; Bhagalpur; Darbhanga; Purnia", "Jharkhand": "Ranchi; East Singhbhum=Jamshedpur; Dhanbad; Bokaro", "Odisha": "Khordha=Bhubaneswar; Cuttack; Sundargarh=Rourkela; Ganjam=Berhampur; Sambalpur; Puri",
    "West Bengal": "Kolkata; Howrah; North 24 Parganas=Salt Lake,Bidhannagar,New Town; Paschim Bardhaman=Durgapur,Asansol; Darjeeling=Siliguri,Darjeeling; Hooghly", "Assam": "Kamrup Metropolitan=Guwahati,Dispur; Dibrugarh; Cachar=Silchar; Jorhat",
    "Tripura": "West Tripura=Agartala", "Meghalaya": "East Khasi Hills=Shillong", "Manipur": "Imphal West=Imphal", "Mizoram": "Aizawl", "Nagaland": "Kohima; Dimapur", "Arunachal Pradesh": "Papum Pare=Itanagar", "Sikkim": "Gangtok",
    "Puducherry": "Puducherry", "Andaman and Nicobar Islands": "South Andaman=Port Blair"}
_OTHER_NAMES = {"Poona": "Pune", "Bombay": "Mumbai", "Bangalore": "Bengaluru", "Bangalore Urban": "Bengaluru Urban", "Mysore": "Mysuru", "Belgaum": "Belagavi", "Hubli": "Hubballi", "Gulbarga": "Kalaburagi", "Bellary": "Ballari", "Mangalore": "Mangaluru",
                "Shimoga": "Shivamogga", "Tumkur": "Tumakuru", "Bijapur": "Vijayapura", "Trivandrum": "Thiruvananthapuram", "Cochin": "Kochi", "Calicut": "Kozhikode", "Trichur": "Thrissur", "Quilon": "Kollam", "Cannanore": "Kannur", "Alleppey": "Alappuzha",
                "Madras": "Chennai", "Trichy": "Tiruchirappalli", "Tuticorin": "Thoothukudi", "Vizag": "Visakhapatnam", "Baroda": "Vadodara", "Calcutta": "Kolkata", "Gurgaon": "Gurugram", "Allahabad": "Prayagraj", "Benares": "Varanasi", "Gauhati": "Guwahati",
                "Panjim": "Panaji", "Pondicherry": "Puducherry", "Nasik": "Nashik", "Naya Raipur": "Nava Raipur", "Atal Nagar": "Nava Raipur"}
_STATE_NAMES = {"Orissa": "Odisha", "Uttaranchal": "Uttarakhand", "NCT of Delhi": "Delhi", "Jammu & Kashmir": "Jammu and Kashmir", "J&K": "Jammu and Kashmir", "Tamilnadu": "Tamil Nadu", "Chattisgarh": "Chhattisgarh", "Telengana": "Telangana"}

TOWN: dict[str, tuple[str, str]] = {}      # town -> (district, state)
DISTRICT: dict[str, str] = {}              # district -> state
for _state, _list in _DISTRICTS.items():
    for _d in _list.split(";"):
        _name, _, _towns = _d.strip().partition("=")
        DISTRICT[_name] = _state
        for _t in (_towns or _name).split(","):
            TOWN[_t.strip()] = (_name, _state)
_REGIONS = {  # a region is any of these places
    "Delhi NCR": ["Delhi", "Noida", "Greater Noida", "Ghaziabad", "Gurugram", "Faridabad"],
    "Mumbai Metropolitan Region": ["Mumbai", "Navi Mumbai", "Thane", "Kalyan", "Panvel", "Vasai", "Bhiwandi", "Mira Bhayandar"]}
_REGION_RX = [("Delhi NCR", r"(?:\bDelhi\s*[-/(]*\s*NCR\b\)?|\bNCR\b(?:\s*[-(]?\s*(?:of\s+)?Delhi\)?)?|\bNational\s+Capital\s+Region\b)"), ("Mumbai Metropolitan Region", r"\bMMR\b|\bMumbai\s+Metropolitan\s+Region\b")]


def _rx(names: Any) -> str:
    return "|".join(r"[\s-]+".join(re.escape(w) for w in re.split(r"[\s-]+", n)) for n in sorted(names, key=len, reverse=True))


# 'Mumbai Road, Pune': the name of a road, a housing society or an office of the State is no place
_NOT_PLACE_AFTER = r"(?!\s+(?:road|rd|highway|naka|street|st|marg|square|chowk|division\w*|improvement|industrial|university|high\s+court|bank)\b)"
_NAME = re.compile(rf"(?<![\w-])(?:(?P<state>{_rx([*STATES, *_STATE_NAMES])})|(?P<town>{_rx({*TOWN, *DISTRICT, *_OTHER_NAMES})}))(?![\w-]){_NOT_PLACE_AFTER}(?P<dist>[ \t]+(?:urban[ \t]+|rural[ \t]+)?dist(?:rict|t)?\b\.?)?", re.I)


def _key(s: str) -> str:
    return re.sub(r"[\s-]+", " ", s).lower()


_CANON = {_key(k): k for k in [*TOWN, *DISTRICT]} | {_key(k): v for k, v in _OTHER_NAMES.items()}
_STATE_CANON = {_key(s): s for s in STATES} | {_key(k): v for k, v in _STATE_NAMES.items()}


@dataclass(frozen=True)
class Place:
    name: str
    level: str            # 'state', 'district', 'town' or 'unknown' (a name the list of places does not hold)
    start: int = 0
    end: int = 0

    @property
    def state(self) -> str | None:
        return self.name if self.level == "state" else DISTRICT.get(self.name) if self.level == "district" else TOWN.get(self.name, (None, None))[1]


def named(text: str | None) -> list[Place]:
    """Every town, district and state a text names, in order. 'Pune' is the town, 'Pune district' the district, 'Delhi' the town and the state."""
    out = []
    for m in _NAME.finditer(text or ""):
        if m.group("state"):
            name = _STATE_CANON[_key(m.group("state"))]
            level = "town" if name in ("Delhi", "Chandigarh", "Puducherry") and not re.search(r"\bstate\s+of\s+$", text[max(0, m.start() - 12):m.start()], re.I) else "state"
            out.append(Place(name, level, m.start(), m.end()))
            continue
        name = _CANON[_key(m.group("town"))]
        before = re.search(r"\bdist(?:rict|t)?\.?\s*(?:of\s+|[:\-]\s*)?$", text[max(0, m.start() - 14):m.start()], re.I)
        level = "district" if m.group("dist") or before or name not in TOWN else "town"
        if level == "district" and name not in DISTRICT:
            name = TOWN[name][0]
        out.append(Place(name, level, m.start(), m.end()))
    return out


# ---------------------------------------------------------------- what a condition asks

@dataclass(frozen=True)
class Asked:
    places: tuple[Place, ...]     # what must be shown; a region is spread into its places (any one of them)
    every: bool                   # each of them ('offices in Pune and Mumbai'), else any one
    label: str
    registered: bool = False      # the registered office itself is asked there: a branch does not show it
    head: bool = False            # the head or corporate office: no branch either; the registered address shows it, with a remark

    def __bool__(self) -> bool:
        return bool(self.places)


_JOIN = re.compile(r"\s*(?:/|,|;|&|\bor\b|\band\b|\bas\s+well\s+as\b|\bboth\b|\beither\b|[()])\s*", re.I)
_OFFICE = r"(?:\b(?:registered|branch|local|regional|corporate|head|zonal|project|support|operational|sales)\s+)*\b(?:offices?|branch(?:es)?|presence|headquarters?|place\s+of\s+business|(?:service|support|development|delivery)\s+cent(?:re|er)s?)\b"
_WHERE = re.compile(rf"(?:{_OFFICE})[^.;]{{0,60}}?\b(?:in|at|within|of|from)\s+(?P<list>[^.;]{{2,220}})", re.I)
# where the list of places ends: 'Mumbai, or an undertaking to ...', 'Pune within one month', 'Kerala and should have ...'
_LIST_END = re.compile(r",?\s*\b(?:or|else|otherwise|and|within|from|for|to|with|which|where|since|having|who|that|as|on|by|during|throughout|commensurate\w*|preferably|so)\b\s+(?!(?:the\s+)?(?:state|city|district|NCT|national)\b)"
                       r"(?=(?:an?\s+|the\s+)?(?:undertak\w*|commit\w*|bidders?|shall|should|must|will|establish\w*|have|has|having|\d|one|two|three|days?|months?|date|award|commensurate|ensur\w*|satisf\w*|sufficient|at\s+least|be|is|proof|cop\w+|its|their|provid\w*|support\w*|the\s+client|client|registered|submit\w*|valid|minimum|project)\b)", re.I)


_OTHER_OFFICE = re.compile(r"\b(?:branch|local|regional|corporate|head|zonal|project|support|operational|sales|any|an)\b(?=[^.;]{0,30}\boffice|\s*/|\s+or\b)|\boffice\s*(?:/|\bor\b|and/or)", re.I)


_ALTERNATIVE = re.compile(r"\b(?:or|else|otherwise|undertak\w*|establish\w*|open|set\s*up|commit\w*)\b", re.I)


def asked(text: str | None) -> Asked:
    """The places an office is asked at; a finer place in a second clause ('a presence in Karnataka with an office in Mysuru') is the one asked."""
    text, got = text or "", None
    end, pos = 0, 0
    while m := _WHERE.search(text, pos):
        pos = m.start("list")  # the next clause may stand inside this one's words
        here = _asked(text, m)
        if not here:
            continue
        if got is None:
            got, end = here, m.start("list")
            continue
        states = {p.name for p in got.places if p.level == "state"}
        if _ALTERNATIVE.search(text, end, m.start("list")) or not all(p.level != "state" and p.state in states for p in here.places):
            break
        got = here
    return got or Asked((), False, "")


def _asked(text: str, m: re.Match) -> Asked:
    """The places an office is asked at. 'Pune, Maharashtra' is one place, 'Maharashtra or Gujarat' any of two, 'Pune and Mumbai' both."""
    if m:
        listing = _LIST_END.split(m.group("list"), maxsplit=1)[0]
        how = text[max(0, m.start() - 40):m.start("list")]
        own = bool(re.search(r"\bregistered\s+(?:and\s+\w+\s+)?office", how, re.I)) and not _OTHER_OFFICE.search(how)
        head = bool(re.search(r"\b(?:head|corporate)\s+(?:office|quarters?)|\bheadquarters?\b", how, re.I)) and not re.search(r"\b(?:registered|branch|local|regional|zonal|project|support|any)\b|/|\bor\b", how, re.I)
        for region, rx in _REGION_RX:
            if re.search(rx, listing, re.I):
                return Asked(tuple(Place(n, "town") for n in _REGIONS[region]), False, region, own, head)
        found = named(listing)
        kept: list[Place] = []
        for i, p in enumerate(found):  # the state behind a town only says where the town is
            inside = [q for q in found[:i] if q.level != "state" and q.state == p.name]
            if p.level == "state" and inside and re.fullmatch(r"[\s,(\-]*(?:(?:in|of)\s+)?(?:the\s+)?(?:state\s+(?:of\s+)?)?", listing[found[i - 1].end:p.start], re.I):
                continue
            kept.append(p)
        rest = _NAME.sub(" # ", listing)
        for raw in _JOIN.split(rest):  # a town the list does not know is asked by its name alone
            w = " ".join(re.sub(r"\b(?:the|city|cities|town|district|region|area|areas|of|limits?|municipal|corporation|only|state|india|anywhere|any\s+(?:part|place|city)|in)\b", " ", raw, flags=re.I).split())
            if w and "#" not in w and re.fullmatch(r"(?:[A-Z][a-z]{2,}(?:[\s-][A-Z][a-z]+){0,2})", w):
                kept.append(Place(w, "unknown"))
        if kept:
            both = bool(re.search(r"\band\b|&|\bboth\b|\bas\s+well\s+as\b", listing, re.I)) and not re.search(r"\bor\b|\bany\b|\beither\b|/", listing, re.I)
            names = list(dict.fromkeys(p.name + (" district" if p.level == "district" and p.name in TOWN else "") for p in kept))
            return Asked(tuple(kept), both and len(names) > 1, (", " if both else " / ").join(names), own, head)
    return Asked((), False, "")


# ---------------------------------------------------------------- where the bidder is

@dataclass
class Address:
    kind: str                     # 'registered', 'principal', 'additional', 'other'
    quote: str
    meta: dict[str, Any]
    pages: dict[int, str]
    page: int
    towns: set[str] = field(default_factory=set)
    districts: set[str] = field(default_factory=set)
    states: set[str] = field(default_factory=set)
    text: str = ""

    def shows(self, p: Place) -> bool:
        if p.level == "state":
            return p.name in self.states
        if p.level == "district":
            return p.name in self.districts
        if p.level == "town":
            return p.name in self.towns
        return bool(re.search(rf"(?<!\w){re.escape(p.name)}(?!\w)", self.text, re.I))


def _address(kind: str, text: str, meta: dict, pages: dict[int, str], page: int, quote: str | None = None) -> Address | None:
    a = Address(kind, quote or text.strip(), meta, pages, page, text=" ".join(text.split()))
    labelled = {k: m.group(1).strip() for k, rx in (("town", r"City\s*/\s*Town\s*/\s*Village\s*:?\s*([^\n|]+)"), ("district", r"\bDistrict\s*:\s*([^\n|]+)"), ("state", r"\bState\s*:\s*([^\n|]+)")) if (m := re.search(rx, text))}
    for p in named(text):
        if p.level == "state" or p.name in ("Delhi", "Chandigarh", "Puducherry"):
            a.states.add(p.state or p.name)
        if p.level == "district":
            a.districts.add(p.name)
        if p.level == "town" and not (labelled.get("town") and _key(p.name) not in _key(labelled["town"])):  # the paper itself says which name is the town
            a.towns.add(p.name)
        if p.level == "town" and p.name in TOWN:
            a.districts.add(TOWN[p.name][0])
        if p.state:
            a.states.add(p.state)
    if labelled.get("state"):  # the paper's own word on the state wins over a town of the same name elsewhere
        a.states = {p.name for p in named(labelled["state"]) if p.level == "state" or p.state} or a.states
    return a if a.states or a.towns or a.districts else None


_PRINCIPAL = re.compile(r"Address\s+of\s+Principal\s+Place\s+of\s*(?:Business)?(?P<a>.{10,600}?)(?=\n\W*(?:6|7)?\.?\W*(?:Date\s+of\s+(?:Liability|Validity)|Period\s+of)|\Z)", re.I | re.S)
_ADDITIONAL = re.compile(r"Additional\s+Places?\s+of\s+Business(?:\(s\))?\s+in\s+the\s+State\s*\d*\s*(?P<a>.{10,900}?)(?=Annexure|Goods\s+and\s+Services\s+Tax|\Z)", re.I | re.S)
_REGISTERED = re.compile(r"registered\s+(?:office|address)[^\n:]{0,40}?(?:is\s+|at\s+|:\s*-?\s*|situated\s+(?:at|in)\s+|located\s+at\s+)(?P<a>.{8,260}?)(?=\n\s*\n|\bCIN\b|\bhas\b|\bhave\b|,?\s*hereby|\Z)", re.I | re.S)


_CIN = re.compile(r"\b[LU]\d{5}([A-Z]{2})\d{4}[A-Z]{3}\d{6}\b")
_ROC = {"MH": "Maharashtra", "KA": "Karnataka", "KL": "Kerala", "TN": "Tamil Nadu", "DL": "Delhi", "GJ": "Gujarat", "AP": "Andhra Pradesh", "TG": "Telangana", "TS": "Telangana", "UP": "Uttar Pradesh", "WB": "West Bengal", "RJ": "Rajasthan",
        "MP": "Madhya Pradesh", "HR": "Haryana", "PB": "Punjab", "OR": "Odisha", "OD": "Odisha", "BR": "Bihar", "JH": "Jharkhand", "CT": "Chhattisgarh", "CG": "Chhattisgarh", "UR": "Uttarakhand", "UK": "Uttarakhand", "GA": "Goa",
        "HP": "Himachal Pradesh", "JK": "Jammu and Kashmir", "AS": "Assam", "CH": "Chandigarh", "PY": "Puducherry"}


def of_bidder(ctx: Any) -> list[Address]:
    """The addresses of the bidder on its own papers, registered ones first."""
    out: list[Address | None] = []
    for d in ctx.company_docs_of("GST Registration", "Incorporation", "Udyam", "CA Certificate", "Memorandum", "Shop and Establishment", "ISO Certificate"):
        kind = str(d.get("document_type") or "").lower()
        meta, pages = ctx.doc(d["id"])
        for n, t in sorted(pages.items()):
            if "incorporation" in kind and (cin := _CIN.search(t)) and cin.group(1) in _ROC:  # the state of the register is that of the registered office
                out.append(Address("registered", cin.group(0), meta, pages, n, states={_ROC[cin.group(1)]}, text=cin.group(0)))
            if "gst" in kind:
                begun = re.search(r"Validity\s*From\s*(\d{2})/(\d{2})/(\d{4})", t)
                if begun and ctx.bid_date and (int(begun.group(3)), int(begun.group(2)), int(begun.group(1))) > (ctx.bid_date.year, ctx.bid_date.month, ctx.bid_date.day):
                    break  # registered after the bid
                if m := _PRINCIPAL.search(t):
                    line = re.search(r"City/Town/Village\s*:?\s*[^\n]+|State\s*:\s*[^\n]+", m.group("a"))
                    out.append(_address("principal", m.group("a"), meta, pages, n, line.group(0).strip() if line else None))
                elif m := re.search(r"(?m)^\W*State\s*:\s*[A-Za-z ]+$", t):
                    out.append(_address("principal", m.group(0), meta, pages, n))
                if m := _ADDITIONAL.search(t):
                    line = next((x for x in m.group("a").splitlines() if named(x)), "")
                    out.append(_address("additional", m.group("a"), meta, pages, n, line.strip() or None))
            elif "iso" in kind or "shop" in kind:
                line = next((x for x in t.splitlines() if [p for p in named(x) if p.level != "state"] and re.search(r"\d{6}|\d{3}\s\d{3}|,", x)), None)
                if line:
                    out.append(_address("other", line, meta, pages, n))
            else:
                for m in _REGISTERED.finditer(t):
                    out.append(_address("registered", m.group("a"), meta, pages, n, m.group(0).strip()))
    rank = {"registered": 0, "principal": 1, "additional": 2, "other": 3}
    return sorted((a for a in out if a), key=lambda a: rank[a.kind])


def state_of_code(code: str | None) -> str | None:
    return STATE_CODES.get(code or "")
