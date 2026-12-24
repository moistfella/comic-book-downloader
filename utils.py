import getpass
import json
import os
import re
import subprocess
import requests


def clean(text):
    return re.sub(r"\s+", " ", text).strip()


def normalize_comic_name(text):
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def normalize_issue(issue):
    if issue is None:
        return None
    s = str(issue).strip()
    return str(int(s)) if s.isdigit() else s


def extract_year(filename):
    match = re.search(r"\((\d{4})\)", filename)
    if match:
        return match.group(1)
    return None


def parse_comic_filename(filename, ignore_packs=True):
    name = re.sub(r"\.(cbz|cbr)$", "", filename, flags=re.IGNORECASE)
    year = extract_year(name)
    name_clean = re.sub(r"\s*\([^)]*\)", "", name).strip()
    hash_match = re.search(r"#\s*(\d+(?:\.\d+)?)", name_clean)
    if hash_match:
        if ignore_packs and re.match(
            r"\s*(?:[-–—+&,]|\bto\b)\s*#?\s*\d+",
            name_clean[hash_match.end() :],
            re.IGNORECASE,
        ):
            return None, None, None
        issue = normalize_issue(hash_match.group(1))
        series = name_clean[: hash_match.start()].strip(" -_–—:")
        return series, issue, year or "Unknown"
    search_clean = name_clean.replace("_", " ")
    numbers = list(re.finditer(r"\b(\d+(?:\.\d+)?)\b", search_clean))
    if not numbers:
        return None, None, None
    idx = len(numbers) - 1
    last = numbers[idx]
    issue = normalize_issue(last.group(0))
    if len(issue) == 4 and (issue.startswith("19") or issue.startswith("20")):
        if len(numbers) > 1:
            idx -= 1
            last = numbers[idx]
            issue = normalize_issue(last.group(0))
        else:
            return None, None, None
    if idx > 0:
        prev = numbers[idx - 1]
        if re.fullmatch(
            r"\s*(?:[-–—+&,]|\bto\b)\s*",
            search_clean[prev.end() : last.start()],
            re.IGNORECASE,
        ) and float(prev.group(0)) < float(last.group(0)):
            if ignore_packs:
                return None, None, None
            last = prev
            issue = normalize_issue(last.group(0))
    series = name_clean[: last.start()].strip(" -_–—:")
    return series, issue, year or "Unknown"


def parse_volume_filename(filename):
    name = re.sub(r"\.(cbz|cbr)$", "", filename, flags=re.IGNORECASE)
    if re.search(r"#\s*\d+", name):
        return None
    year = extract_year(name) or "Unknown"
    name_clean = re.sub(r"\s*(?:\([^)]*\)|\[[^\]]*\])", "", name).strip()
    vol_match = re.search(r"\b(vol|v|volume)\.?\s*0*(\d+)\b", name_clean, re.IGNORECASE)
    if not vol_match:
        return None
    post_raw = name_clean[vol_match.end() :].strip()
    if vol_match.group(1).lower() == "v" and re.match(r"^\d+\b", post_raw):
        return None
    vol_num = str(int(vol_match.group(2)))
    series_raw = name_clean[: vol_match.start()].strip()
    series = re.sub(r"\s+", " ", series_raw).strip(" -_:")
    if not series:
        return None
    subtitle = re.sub(r"^[^\w]+", "", post_raw).strip()
    subtitle = re.sub(r"\b(tpb)\b", "", subtitle, flags=re.IGNORECASE).strip(" -_:")
    return series, vol_num, re.sub(r"\s+", " ", subtitle), year


def format_volume_name(series, vol_num, subtitle, year, ext=".cbz"):
    ext = ext.lower() if ext and ext.lower() in (".cbz", ".cbr") else ".cbz"
    if subtitle:
        return f"{series} Vol. {vol_num} - {subtitle} ({year}){ext}"
    return f"{series} Vol. {vol_num} ({year}){ext}"


def match_title_to_issue(title, comic, issue, ignore_packs=True):
    clean_comic = re.sub(r"^the\s+", "", comic.lower().strip())
    escaped_comic = re.escape(clean_comic)
    target_issue = re.escape(normalize_issue(issue))
    pattern = (
        rf"^(?:the\s+)?{escaped_comic}\b\s*(?:#|–|-|_)?\s*0*{target_issue}\b(?!\.\d)"
    )
    if ignore_packs:
        pattern += r"(?!\s*(?:[-–—+&,]|\bto\b)\s*#?\s*\d)"
    banned = [
        "vol",
        "collection",
        "omnibus",
        "tpb",
        "incursion",
        "special",
        "annual",
        "w.i.p",
    ]
    t = title.lower()
    banned_pattern = rf"\b(?:{'|'.join(re.escape(b) for b in banned)})\b"
    if re.search(banned_pattern, t):
        return False
    if re.search(pattern, t):
        return True
    return False


def find_exact_issue(
    results, comic, issue, ignore_packs=True, year=None, year_range=None
):
    if year_range is not None:
        low, high = year_range
        matches = []
        undated = None
        for title, url in results:
            if not match_title_to_issue(title, comic, issue, ignore_packs=ignore_packs):
                continue
            y = extract_year(title)
            if y and low <= int(y) <= high:
                matches.append((int(y), url))
            elif not y and undated is None:
                undated = url
        if matches:
            target = int(year) if year and str(year).isdigit() else (low + high) // 2
            matches.sort(key=lambda m: abs(m[0] - target))
            return matches[0][1]
        return undated
    if year and year != "Unknown":
        for title, url in results:
            if extract_year(title) == str(year) and match_title_to_issue(
                title, comic, issue, ignore_packs=ignore_packs
            ):
                return url
    for title, url in results:
        if match_title_to_issue(title, comic, issue, ignore_packs=ignore_packs):
            return url
    return None


def preprocess_search_query(query):
    q = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", query)
    words = {
        "supersons": "super sons",
        "spiderman": "spider man",
        "ironman": "iron man",
        "wonderwoman": "wonder woman",
        "xmen": "x-men",
        "x men": "x-men",
        "spidergwen": "spider gwen",
        "spiderwoman": "spider woman",
        "greenlantern": "green lantern",
        "greenarrow": "green arrow",
        "ghostrider": "ghost rider",
        "starwars": "star wars",
        "blackpanther": "black panther",
        "blackwidow": "black widow",
        "captainamerica": "captain america",
        "moonknight": "moon knight",
        "redhood": "red hood",
        "redrobin": "red robin",
        "blackcanary": "black canary",
        "poisonivy": "poison ivy",
        "harleyquinn": "harley quinn",
        "swampthing": "swamp thing",
        "teenttians": "teen titans",
        "teentitans": "teen titans",
        "killerfrost": "killer frost",
        "beastboy": "beast boy",
        "silversurfer": "silver surfer",
        "doctorstrange": "doctor strange",
        "doctordoom": "doctor doom",
        "ironfist": "iron fist",
        "lukecage": "luke cage",
        "antman": "ant man",
        "msmarvel": "ms marvel",
        "captainmarvel": "captain marvel",
        "squirrelgirl": "squirrel girl",
        "fantasticfour": "fantastic four",
        "newmutants": "new mutants",
        "starlord": "star lord",
        "wintersolider": "winter soldier",
        "winter solider": "winter soldier",
        "wintersoldier": "winter soldier",
        "falconandwintersoldier": "falcon and winter soldier",
        "judgedredd": "judge dredd",
        "redsonja": "red sonja",
        "tankgirl": "tank girl",
        "drstrange": "doctor strange",
        "dr strange": "doctor strange",
    }
    for k, v in words.items():
        q = re.sub(rf"\b{re.escape(k)}\b", v, q, flags=re.IGNORECASE)
    return q


def sanitize_text(text):
    try:
        username = getpass.getuser()
        if username:
            text = text.replace(username, "<USER>")
            text = text.replace(username.lower(), "<USER>")
            text = text.replace(username.upper(), "<USER>")
    except Exception:
        pass
    return text


def check_for_updates():
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        local_sha = res.stdout.strip()
        if not local_sha:
            return False

        r = requests.get(
            "https://api.github.com/repos/moistfella/comic-book-downloader/commits/main",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=5,
        )
        if r.status_code == 200:
            remote_sha = r.json().get("sha", "")
            if remote_sha and remote_sha != local_sha:
                return True
    except Exception:
        pass
    return False


def load_config():
    config_path = "config.json"
    default_config = {"check_updates": True, "ignore_packs": True}
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                return {**default_config, **json.load(f)}
        except Exception:
            pass
    return default_config


def save_config(config):
    try:
        with open("config.json", "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4)
    except Exception:
        pass
