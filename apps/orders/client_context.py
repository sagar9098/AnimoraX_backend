"""Limited client-reported attribution, never used for authorization or fraud proof."""

import re


def clean(value, limit=160):
    return re.sub(r"[\x00-\x1f\x7f]", "", str(value or ""))[:limit]


def request_client(request):
    ua = clean(request.headers.get("User-Agent"), 512)
    reported = request.headers.get("X-Client-Platform", "").lower()
    source = "app" if reported in {"android", "ios", "customer_app"} else "website"
    os_name = next(
        (
            name
            for needle, name in [
                ("android", "Android"),
                ("iphone", "iOS"),
                ("ipad", "iPadOS"),
                ("windows", "Windows"),
                ("macintosh", "macOS"),
                ("linux", "Linux"),
            ]
            if needle in ua.lower()
        ),
        "Unknown",
    )
    browser = next(
        (
            name
            for needle, name in [
                ("edg/", "Edge"),
                ("opr/", "Opera"),
                ("firefox/", "Firefox"),
                ("chrome/", "Chrome"),
                ("safari/", "Safari"),
            ]
            if needle in ua.lower()
        ),
        "Unknown",
    )
    return {
        "source": source,
        "platform": reported if source == "app" else "web",
        "device": clean(request.headers.get("X-Client-Device"))
        if source == "app"
        else (
            "Mobile browser"
            if any(x in ua.lower() for x in ("mobile", "android", "iphone"))
            else "Desktop/tablet browser"
        ),
        "os": clean(request.headers.get("X-Client-OS")) if source == "app" else os_name,
        "browser": "Native app" if source == "app" else browser,
        "app_version": clean(request.headers.get("X-Client-Version"), 40)
        if source == "app"
        else "",
        "user_agent": ua,
        "attribution": "client_reported",
    }
