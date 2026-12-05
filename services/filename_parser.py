import re
import unicodedata
from dataclasses import dataclass
from datetime import date

EXTENSION = re.compile(r"\.([a-zA-Z][a-zA-Z0-9]{0,15})$")
KNOWN_EXTENSIONS = {
    "mkv",
    "mp4",
    "avi",
    "mov",
    "webm",
    "m4v",
    "mpg",
    "mpeg",
    "ts",
    "wmv",
    "flv",
    "3gp",
    "pdf",
    "zip",
    "rar",
    "7z",
    "gz",
    "tar",
    "srt",
    "ass",
    "vtt",
    "txt",
    "m4a",
    "mp3",
}
EPISODE = re.compile(
    r"\b(?:s(?:eason)?\s*0*(\d{1,3})(?:\s*[- ]?\s*e(?:p(?:isode)?)?\s*0*(\d{1,4})(?=\b|e\d))?(?=\b|e\d)|"
    r"(\d{1,3})x(\d{1,4})\b)",
    re.IGNORECASE,
)
RELEASE = re.compile(
    r"\b(?:\d{3,4}[pi]|[248]k|web[ -]?(?:dl|rip)|blu[ -]?ray|b[dr]rip|hdtv|"
    r"x26[45]|h\s*26[45]|hevc|av1|aac|hdr10|dvdrip|repack|remux|proper|multi[ -]?audio)\b",
    re.IGNORECASE,
)
YEAR = re.compile(r"(?<!\d)(18\d{2}|19\d{2}|20\d{2})(?!\d)")
ABSOLUTE_EPISODE = re.compile(r"\s+-\s+(\d{1,3})(?:v\d)?\s*(?=$|\[)", re.IGNORECASE)
EPISODE_RANGE = re.compile(
    r"(?:^|\s)(?:-\s*(?:e(?:p)?\s*)?\d{1,4}|e(?:p)?\s*\d{1,4})(?![\w])", re.IGNORECASE
)


@dataclass(frozen=True)
class ParsedName:
    title: str
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    multi_episode: bool = False


def file_extension(name: str) -> str | None:
    match = EXTENSION.search(name.strip())
    return match[1].lower() if match else None


def parse_filename(name: str) -> ParsedName:
    name = unicodedata.normalize("NFKC", name.strip())[:500]
    if file_extension(name) in KNOWN_EXTENSIONS:
        name = EXTENSION.sub("", name)
    name = re.sub(r"^\s*\[[^\]]+\]\s*", "", name)
    name = re.sub(r"[._]+", " ", name)
    match = EPISODE.search(name)
    multi_episode = bool(
        match and (match[2] or match[4]) and EPISODE_RANGE.match(name[match.end() :])
    )
    if match:
        season = int(match[1] or match[3])
        episode = int(match[2] or match[4]) if match[2] or match[4] else None
        name = name[: match.start()]
    else:
        season = episode = None
    absolute = ABSOLUTE_EPISODE.search(name) if not match else None
    if absolute:
        episode = int(absolute[1])
        name = name[: absolute.start()]
    release = RELEASE.search(name)
    if release:
        name = name[: release.start()]
    name = name.strip(" [](){}-–—")
    year = None
    for candidate in reversed(list(YEAR.finditer(name))):
        prefix = name[: candidate.start()].strip(" [](){}-–—")
        suffix = name[candidate.end() :].strip(" [](){}-–—")
        if prefix and not suffix and 1870 <= int(candidate[1]) <= date.today().year + 2:
            year = int(candidate[1])
            name = prefix
            break
    return ParsedName(" ".join(name.split()), year, season, episode, multi_episode)
