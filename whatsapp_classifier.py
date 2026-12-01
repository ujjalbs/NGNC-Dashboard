"""NGNC WhatsApp Message Classifier & Entity Extractor.

Ported from the battle-tested Bangla / Banglish / English telecom rules of
WhatsApp Autopilot (`issueTaxonomy.js`, `ruleExtractor.js`, `resolutionDetector.js`)
and extended specifically for NGNC Installation & Troubleshoot operations.
"""

import re
import unicodedata

BENGALI_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
WORD_CHAR = r"A-Za-z0-9\u0980-\u09FF"
SUFFIX = r"(?:r|er|s|ta|ti|te|ke|tar|টা|টি|টির|টাও|র|রা|ের|ে|ি|ী|য়|তে|কে|দের|গুলো|গুলা|ই|ও)?"

ISSUE_LABELS = {
    # Installation & Provisioning
    "installation": "New Link / Installation",
    "olt_provisioning": "OLT / ONU / VLAN Provisioning",
    "fiber_splicing": "Fiber Pulling / Splicing",
    "link_shifting": "Link Shifting / Migration",
    # Troubleshoot & Faults
    "fiber_los": "Fiber LOS / Cut / Red Light",
    "no_internet": "No Internet / Link Down",
    "pppoe_disconnect": "PPPoE Disconnect / Login Fail",
    "router_offline": "Router / MikroTik Down",
    "network_equipment": "OLT / PON / Switch / BGP",
    "slow_internet": "Slow Speed / Peak Hour",
    "high_ping": "High Ping / Packet Loss",
    "video_buffering": "Video Buffering / Stream Lag",
    "credential_reset": "Password / MAC Clear",
    "bandwidth_change": "Bandwidth / Cap Change",
    "site_specific": "Specific Site / App Issue",
    "power_issue": "Power / IPS Issue",
    # General / Resolution
    "resolution": "Resolved / Confirmed",
    "general": "General / Chat",
}

INSTALLATION_KEYWORDS = {
    "installation": [
        "install", "installation", "new connection", "new link", "new client", "new user",
        "commissioning", "activation", "activate", "handover", "handoff", "turn up",
        "link up kore", "line up kore", "new id", "id create", "pppoe create", "create kore",
        "ইনস্টল", "ইনস্টলেশন", "নতুন লাইন", "নতুন সংযোগ", "নতুন লিংক", "কমিশনিং",
        "অ্যাক্টিভ", "এক্টিভ", "হ্যান্ডওভার", "ক্রিয়েট", "নতুন আইডি",
    ],
    "olt_provisioning": [
        "olt setup", "olt config", "olt configuration", "onu config", "onu add", "onu register",
        "onu bind", "vlan add", "vlan create", "vlan tag", "vlan pass", "vlan assign",
        "port config", "port open", "port enable", "ip assign", "bw assign", "provisioning",
        "vsol config", "bdcom config", "huawei config", "zte config",
        "ওএলটি সেটআপ", "ওএলটি কনফিগ", "ওএনইউ কনফিগ", "ভিল্যান", "পোর্ট অন", "আইপি এড",
    ],
    "fiber_splicing": [
        "splicing", "splice", "fiber pull", "cable pull", "drop wire", "tj box", "subbox",
        "core join", "core splice", "otdr", "route check", "cable run",
        "স্প্লাইসিং", "তার টানা", "ফাইবার টানা", "টিজে বক্স",
    ],
    "link_shifting": [
        "shifting", "shift kore", "line shift", "onu shift", "pop change", "relocation",
        "migration", "migrate", "শিফটিং", "শিফট", "মাইগ্রেশন",
    ],
}

TROUBLESHOOT_KEYWORDS = {
    "fiber_los": [
        "los", "fiber los", "red light", "lal light", "lal bati", "laal bati", "lal batti",
        "los light", "onu te lal", "fiber cut", "fiber issue", "fiber problem", "pech kot",
        "pach kot", "patch cord", "pach cord", "pech cord", "onu change", "onu chenge",
        "lejar", "lezar", "lazer", "laser", "rx power", "tx power", "high power", "low power",
        "লেজার", "লেজা", "ওএনইউ", "পেচ কট", "লাল বাতি", "লাল লাইট", "ফাইবার কাটা", "তার কাটা", "ফাইবার সমস্যা",
    ],
    "router_offline": [
        "router off", "router down", "router offline", "gateway down", "mikrotik down",
        "mikrotik offline", "bras down", "pe down", "রাউটার বন্ধ", "রাউটার অফ", "রাউটার কাজ করছে না",
    ],
    "pppoe_disconnect": [
        "pppoe", "pppoe disconnect", "bar bar disconnect", "disconnect", "reconnect",
        "login fail", "authentication failed", "pass error", "username error",
        "বার বার কেটে যায়", "বারবার কেটে যায়", "কেটে যাচ্ছে", "কেটে যায়", "সংযোগ বিচ্ছিন্ন", "লগইন হচ্ছে না",
    ],
    "no_internet": [
        "no internet", "net nai", "net nei", "net nehi", "net off", "internet nai", "internet nei",
        "internet off", "down", "offline", "ofline", "oflain", "connection nai", "connection nei",
        "kaj korce na", "kaj kortece na", "kaaj korce na", "kaj korchena", "dead", "no connection",
        "up hocche na", "up hosche na", "up hoche na", "up hoy na", "up hoche nai", "up hoy nai",
        "line nai", "line off", "line bondho", "lain nai", "lain off", "chole na", "cholena",
        "cholche na", "cholchena", "cholse na", "net pai na", "net pacchi na", "chalu hocche na",
        "নো ইন্টারনেট", "নেট নাই", "নেট নেই", "নেট বন্ধ", "নেট আসছে না", "নেট পাচ্ছি না",
        "ইন্টারনেট নাই", "ইন্টারনেট নেই", "ইন্টারনেট বন্ধ", "কাজ করছে না", "চলছে না",
        "লাইন নাই", "লাইন নেই", "লাইন বন্ধ", "চালু হচ্ছে না", "আপ হচ্ছে না", "অফ দেখাচ্ছে",
    ],
    "network_equipment": [
        "bgp", "ospf", "mpls", "flap", "flapping", "port flap", "crc", "error packet",
        "sfp", "pon down", "pon port", "olt down", "record inexistent", "mac missing",
        "no hit", "hit nai", "hit pacchi na", "tshoot", "troubleshoot", "trouble shoot",
        "ট্রাবলশুট", "ফ্ল্যাপ", "ম্যাক পাচ্ছে না", "হিট নাই",
    ],
    "video_buffering": [
        "buffering", "bufering", "baffering", "video atke", "video atka", "atke jay", "atka jai",
        "ghurtese", "khali ghore", "sudhu ghore", "বাফারিং", "খালি ঘোরে", "ভিডিও আটকে",
    ],
    "high_ping": [
        "high ping", "ping high", "ping besi", "ping beshi", "ping onek", "ping barche",
        "packet loss", "loss", "latency", "lag", "game lag", "spike",
        "পিং বেশি", "পিং হাই", "ল্যাগ", "লস",
    ],
    "slow_internet": [
        "slow", "slow internet", "slow hocche", "solo", "speed kom", "speed nei", "low speed",
        "pick hour", "peak hour", "pik hour", "rate a slow", "raate slow", "স্লো", "সলো",
        "ধীর", "স্পিড কম", "গতি কম", "পিক আওয়ার",
    ],
    "credential_reset": [
        "pass kore den", "pass koren", "password change", "pass change", "mac clear",
        "mac clier", "mac klear", "mac chenge", "mac change", "reset kore den",
        "পাসওয়ার্ড", "পাস করে দেন", "ম্যাক ক্লিয়ার", "মেক ক্লিয়ার", "রিসেট করে",
    ],
    "bandwidth_change": [
        "cap kore", "cap din", "speed barai", "speed bariye", "mb kore den", "mbps kore den",
        "upgrade kore", "downgrade", "ক্যাপ করে", "স্পিড বাড়িয়ে", "এমবি করে দেন",
    ],
    "site_specific": [
        "youtube", "facebook", "tiktok", "netflix", "site khulche na", "website khulche na",
        "ইউটিউব", "ফেসবুক", "সাইট খুলছে না",
    ],
    "power_issue": [
        "current nai", "karent nai", "karynt nai", "electricity problem", "ips problem",
        "ips off", "কারেন্ট নাই", "বিদ্যুৎ নাই", "আইপিএস", "লোডশেডিং",
    ],
}

INSTALLATION_PATTERNS = [
    re.compile(r"\bCR[-#\s]*\d{3,8}\b", re.I),
    re.compile(r"\b(new|notun|নতুন)\b[\s\S]{0,28}\b(link|line|connection|onu|olt|client|id|লাইন|লিংক|সংযোগ)\b", re.I),
    re.compile(r"\b(olt|onu|vlan|port|pppoe)\b[\s\S]{0,24}\b(setup|config|configure|create|add|assign|bind|register|কনফিগ|সেটআপ)\b", re.I),
]

TROUBLESHOOT_PATTERNS = [
    re.compile(r"\b(olt|pon|onu|ont|bgp|pe|bras|link)\b[\s\S]{0,30}\b(down|dead|off|problem|issue|los|fault|flap|drop|red ?light|lal ?bati|up ?nai|up ?hocche ?na|kaj ?korche ?na)\b", re.I),
    re.compile(r"\b(down|dead|problem|issue|los|fault|flap)\b[\s\S]{0,30}\b(olt|pon|onu|ont|bgp|pe|bras|link)\b", re.I),
    re.compile(r"(ওএলটি|ওএনইউ|লিংক|লাইন)[\s\S]{0,28}(ডাউন|সমস্যা|লাল|বন্ধ|কেটে|কাজ\s*করছে\s*না)", re.I),
    re.compile(r"(?:rx|tx|optical|laser|power)\s*[:=-]?\s*-\d{2}(?:\.\d+)?\s*(?:dbm)?", re.I),
]

RESOLUTION_PATTERNS = [
    re.compile(r"^\s*(?:ok(?:ay)?|oky|done|solved|fixed|resolved|up|thik ache|thik hoyeche|hoyeche|hoise|net ase|line ok|all ok|thanks|thank you|dhonnobad|ধন্যবাদ|হয়েছে|হইছে|ঠিক আছে|সলভড?)\s*[.!👍✅🙏]*\s*$", re.I),
    re.compile(r"\b(issue resolved|problem solved|line up now|now up|link up ok|solved vai|done vai|ok ache ekhon|চলে আসছে|এখন ঠিক)\b", re.I),
]

NOISE_GREETINGS = re.compile(
    r"^\s*(?:hi|hello|hey|assalamu ?alaikum|wa ?alaikum|salam|good morning|good evening|vai|sir|dada|জি|হ্যালো|সালাম)\s*[.!🙏]*\s*$",
    re.I,
)

BD_PHONE_RE = re.compile(r"(?<!\d)(?:\+?88)?01[3-9]\d{2}[-\s]?\d{6}(?!\d)")
CR_RE = re.compile(r"\b(CR[-#]?\s*\d{3,8})\b", re.I)
TKI_RE = re.compile(r"\b(TKI[-#]?\s*\d{3,10})\b", re.I)
EXPLICIT_CLIENT_ID_RE = re.compile(
    r"\b(?:client|customer|user|pppoe|username|link|id|আইডি|গ্রাহক)\b[\s:#.\-]*([A-Za-z0-9_.-]{3,32})",
    re.I,
)
NUMERIC_ID_RE = re.compile(r"\b(\d{4,8})\b")
VLAN_RE = re.compile(r"\bvlan[\s:#=-]*(\d{1,4})\b", re.I)
OLT_PON_RE = re.compile(r"\b((?:olt|pon|epon|gpon)[\s:#/-]*[A-Za-z0-9_./-]{1,20})\b", re.I)
DBM_RE = re.compile(r"-\d{2}(?:\.\d{1,2})?\s*dBm", re.I)

_WORD_CACHE = {}


def to_nfc(text):
    return unicodedata.normalize("NFC", text or "")


def _has_word(norm_lower_text, word):
    rx = _WORD_CACHE.get(word)
    if rx is None:
        esc = re.escape(word)
        rx = re.compile(rf"(?<![{WORD_CHAR}]){esc}{SUFFIX}(?![{WORD_CHAR}])", re.UNICODE)
        _WORD_CACHE[word] = rx
    return bool(rx.search(norm_lower_text))


def extract_entities(raw_text):
    norm = to_nfc(raw_text).translate(BENGALI_DIGITS)
    masked = BD_PHONE_RE.sub(" ", norm)
    ids = []
    for m in CR_RE.findall(masked):
        val = re.sub(r"\s+", "", m.upper())
        if val not in ids:
            ids.append(val)
    for m in TKI_RE.findall(masked):
        val = re.sub(r"\s+", "", m.upper())
        if val not in ids:
            ids.append(val)
    for m in EXPLICIT_CLIENT_ID_RE.findall(masked):
        if any(ch.isdigit() for ch in m) and m not in ids:
            ids.append(m)
    vlans = VLAN_RE.findall(masked)
    olts = OLT_PON_RE.findall(masked)
    dbms = DBM_RE.findall(masked)
    vlan_set = set(vlans)
    for m in NUMERIC_ID_RE.findall(masked):
        if m in vlan_set:
            continue
        if not m.startswith("0") and m not in ids and not any(m in x for x in ids):
            ids.append(m)
    meta = {}
    if vlans:
        meta["vlan"] = vlans[0]
    if olts:
        meta["device"] = olts[0]
    if dbms:
        meta["power"] = dbms[0]
    return ids[:6], meta


def is_resolution_message(text):
    norm = to_nfc(text).strip()
    if not norm:
        return False
    return any(p.search(norm) for p in RESOLUTION_PATTERNS)


def classify_whatsapp_message(text, group_tag="unassigned", direction="in"):
    """Classify a WhatsApp message into NGNC Installation / Troubleshoot / General."""
    norm = to_nfc(text).strip()
    low = norm.lower()
    ids, meta = extract_entities(norm)
    resolved = is_resolution_message(norm)

    if not norm:
        return {
            "ngnc_domain": "general",
            "category": "general",
            "category_label": ISSUE_LABELS["general"],
            "is_resolution": False,
            "extracted_ids": [],
            "meta": {},
        }

    inst_matches = []
    for cat, kws in INSTALLATION_KEYWORDS.items():
        if any(_has_word(low, to_nfc(w).lower()) for w in kws):
            inst_matches.append(cat)
    if not inst_matches and any(p.search(norm) for p in INSTALLATION_PATTERNS):
        inst_matches.append("installation")

    ts_matches = []
    for cat, kws in TROUBLESHOOT_KEYWORDS.items():
        if any(_has_word(low, to_nfc(w).lower()) for w in kws):
            ts_matches.append(cat)
    if not ts_matches and any(p.search(norm) for p in TROUBLESHOOT_PATTERNS):
        ts_matches.append("network_equipment")

    # Determine domain: explicit troubleshoot beats installation when fault words exist,
    # unless group is explicitly installation-only and message has no severe fault keywords.
    if group_tag == "sat":
        cat = (ts_matches[0] if ts_matches else (inst_matches[0] if inst_matches else ("resolution" if resolved else "installation")))
        if not NOISE_GREETINGS.match(norm) or ts_matches or inst_matches or resolved or ids or meta:
            return {
                "ngnc_domain": "sat",
                "category": cat,
                "category_label": ISSUE_LABELS.get(cat, "SAT & NGNC"),
                "is_resolution": resolved,
                "extracted_ids": ids,
                "meta": meta,
            }

    if ts_matches and not (inst_matches and ts_matches == ["network_equipment"] and group_tag == "installation"):
        cat = ts_matches[0]
        return {
            "ngnc_domain": "troubleshoot",
            "category": cat,
            "category_label": ISSUE_LABELS.get(cat, cat),
            "is_resolution": resolved,
            "extracted_ids": ids,
            "meta": meta,
        }

    if inst_matches:
        cat = inst_matches[0]
        return {
            "ngnc_domain": "installation",
            "category": cat,
            "category_label": ISSUE_LABELS.get(cat, cat),
            "is_resolution": resolved,
            "extracted_ids": ids,
            "meta": meta,
        }

    # If the sender's group is explicitly tagged installation or troubleshoot and the message isn't pure greeting noise
    if group_tag in ("installation", "troubleshoot", "both") and not NOISE_GREETINGS.match(norm):
        if resolved:
            return {
                "ngnc_domain": group_tag if group_tag != "both" else "troubleshoot",
                "category": "resolution",
                "category_label": ISSUE_LABELS["resolution"],
                "is_resolution": True,
                "extracted_ids": ids,
                "meta": meta,
            }
        if group_tag == "installation":
            return {
                "ngnc_domain": "installation",
                "category": "installation",
                "category_label": ISSUE_LABELS["installation"],
                "is_resolution": False,
                "extracted_ids": ids,
                "meta": meta,
            }
        if group_tag == "troubleshoot":
            return {
                "ngnc_domain": "troubleshoot",
                "category": "network_equipment",
                "category_label": ISSUE_LABELS["network_equipment"],
                "is_resolution": False,
                "extracted_ids": ids,
                "meta": meta,
            }
        # group_tag == "both" and contains ID/device/link clue
        if ids or meta or len(norm) >= 12:
            return {
                "ngnc_domain": "troubleshoot",
                "category": "network_equipment",
                "category_label": ISSUE_LABELS["network_equipment"],
                "is_resolution": False,
                "extracted_ids": ids,
                "meta": meta,
            }

    if resolved:
        return {
            "ngnc_domain": "general",
            "category": "resolution",
            "category_label": ISSUE_LABELS["resolution"],
            "is_resolution": True,
            "extracted_ids": ids,
            "meta": meta,
        }

    return {
        "ngnc_domain": "general",
        "category": "general",
        "category_label": ISSUE_LABELS["general"],
        "is_resolution": False,
        "extracted_ids": ids,
        "meta": meta,
    }
