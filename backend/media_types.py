from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import parse_qs, urlsplit


MediaType = Literal["image", "note", "video", "youtube_video", "youtube_short", "instagram_reel", "article", "link"]

IMAGE_EXTENSIONS = {".avif", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"}
VIDEO_EXTENSIONS = {".m4v", ".mov", ".mp4", ".ogv", ".webm"}


def detect_media_type(kind: str, url: str | None) -> MediaType:
    if kind == "image":
        return "image"
    if kind == "note":
        return "note"
    if not url:
        return "link"

    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").removeprefix("www.")
    except ValueError:
        return "link"
    parts = parsed.path.strip("/").split("/")

    if host == "youtu.be" and parts[0]:
        return "youtube_video"
    if host in {"youtube.com", "m.youtube.com", "music.youtube.com"}:
        if parts[0] == "shorts" and len(parts) > 1:
            return "youtube_short"
        if parts == ["watch"] and parse_qs(parsed.query).get("v"):
            return "youtube_video"
        if parts[0] in {"embed", "live"} and len(parts) > 1:
            return "youtube_video"
    if host in {"instagram.com", "m.instagram.com"} and parts[0] in {"reel", "reels"} and len(parts) > 1:
        return "instagram_reel"

    extension = PurePosixPath(parsed.path).suffix.lower()
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if host == "medium.com" and len(parts) > 1 and parts[0] not in {"tag", "search", "about", "me"}:
        return "article"
    if host.endswith(".substack.com") and parts[0] == "p" and len(parts) > 1:
        return "article"
    if len(parts) > 1 and parts[0] in {"blog", "posts", "articles"}:
        return "article"
    return "link"
