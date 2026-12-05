CATEGORIES = {
    "hollywood": "Hollywood Movies",
    "indian": "Indian Movies",
    "telugu": "Telugu Movies",
    "tamil": "Tamil Movies",
    "hindi": "Hindi Movies",
    "series": "Web Series",
    "anime": "Anime",
    "cartoons": "Cartoons",
    "other": "Other",
}
LANGUAGES = {
    "en": "English",
    "te": "Telugu",
    "ta": "Tamil",
    "hi": "Hindi",
    "ml": "Malayalam",
    "kn": "Kannada",
    "bn": "Bengali",
    "mr": "Marathi",
    "pa": "Punjabi",
    "gu": "Gujarati",
    "or": "Odia",
    "as": "Assamese",
    "ur": "Urdu",
    "sa": "Sanskrit",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "fr": "French",
    "es": "Spanish",
    "de": "German",
}
INDIAN_LANGUAGES = {
    "te",
    "ta",
    "hi",
    "ml",
    "kn",
    "bn",
    "mr",
    "pa",
    "gu",
    "or",
    "as",
    "ur",
    "sa",
    "bho",
}
LANGUAGE_CATEGORIES = {"te": "telugu", "ta": "tamil", "hi": "hindi"}


def classify(kind: str, language: str, countries: list[str], genres: list[str]) -> str:
    if "animation" in {genre.casefold() for genre in genres}:
        return "anime" if ("JP" in countries or language == "ja") else "cartoons"
    if kind == "tv":
        return "series"
    if (
        "IN" in countries
        or (not countries and language in INDIAN_LANGUAGES)
        or language in LANGUAGE_CATEGORIES
    ):
        return LANGUAGE_CATEGORIES.get(language, "indian")
    if "US" in countries or (not countries and language == "en"):
        return "hollywood"
    return "other"


def destination(category: str, routes: dict) -> tuple[int | None, str]:
    primary = routes[category]
    if not primary.enabled:
        return None, f"{CATEGORIES[category]} is disabled."
    if primary.chat_id:
        return primary.chat_id, ""
    if category in LANGUAGE_CATEGORIES.values():
        fallback = routes["indian"]
        if fallback.enabled and fallback.chat_id:
            return fallback.chat_id, ""
    return None, f"No destination configured for {CATEGORIES[category]}."
