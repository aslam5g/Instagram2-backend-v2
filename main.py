"""
FetchReel — Instagram Video/Photo/Reel Downloader Backend
Uses Instagram's public embed page (no login, no cookies required).
Only works for PUBLIC posts — private accounts are not supported.
"""

import re
import json
import functools
import asyncio

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="FetchReel Instagram Downloader API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# Matches instagram.com/p/{shortcode}, /reel/{shortcode}, /tv/{shortcode}
SHORTCODE_RE = re.compile(r"instagram\.com/(?:p|reel|tv)/([A-Za-z0-9_-]+)")


class VideoRequest(BaseModel):
    url: str


def extract_shortcode(url: str) -> str | None:
    match = SHORTCODE_RE.search(url)
    return match.group(1) if match else None


def scrape_embed_page(shortcode: str) -> dict:
    """
    Fetches Instagram's public embed page for a post and extracts
    video/image URLs, caption, and author from the embedded JSON/HTML.
    This page is public because Instagram built it for external sites
    to embed posts — it does not require login.
    """
    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"

    with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=15) as client:
        resp = client.get(embed_url)

    if resp.status_code != 200:
        raise ValueError("Instagram did not return this post. It may be private or removed.")

    html = resp.text

    # Try to find the shared data script (contains contextJSON / additionalData)
    result = {
        "title": None,
        "author": None,
        "thumbnail": None,
        "medias": [],
    }

    # 1. Look for og:video / og:image meta tags (works for single video/photo posts)
    video_match = re.search(r'<meta property="og:video" content="([^"]+)"', html)
    image_match = re.search(r'<meta property="og:image" content="([^"]+)"', html)
    title_match = re.search(r'<meta property="og:title" content="([^"]+)"', html)

    if title_match:
        result["title"] = title_match.group(1)

    if image_match:
        result["thumbnail"] = image_match.group(1).replace("&amp;", "&")

    if video_match:
        result["medias"].append({
            "quality": "Video (HD)",
            "type": "video",
            "extension": "mp4",
            "data_size": 0,
            "url": video_match.group(1).replace("&amp;", "&"),
        })
    elif image_match:
        # Photo-only post — no video meta tag found
        result["medias"].append({
            "quality": "Photo",
            "type": "image",
            "extension": "jpg",
            "data_size": 0,
            "url": image_match.group(1).replace("&amp;", "&"),
        })

    # 2. Try to find the author username from the embed page markup
    author_match = re.search(r'class="[^"]*UsernameText[^"]*"[^>]*>([^<]+)<', html)
    if author_match:
        result["author"] = author_match.group(1).strip()
    else:
        # Fallback: try Owner name pattern sometimes present
        owner_match = re.search(r'"owner":\s*{\s*"username":\s*"([^"]+)"', html)
        if owner_match:
            result["author"] = owner_match.group(1)

    if not result["medias"]:
        raise ValueError(
            "Could not find any downloadable media. The post may be private, "
            "age-restricted, or removed."
        )

    if not result["title"]:
        result["title"] = "Instagram Post"

    if not result["author"]:
        result["author"] = "Unknown"

    return result


@app.get("/")
async def root():
    return {"status": "ok", "message": "FetchReel Instagram Downloader API is running"}


@app.post("/api/fetch")
async def fetch_video(request: VideoRequest):
    url = request.url.strip()

    if not url:
        raise HTTPException(status_code=400, detail="URL is required")

    if "instagram.com" not in url:
        raise HTTPException(status_code=400, detail="Only Instagram links are supported")

    shortcode = extract_shortcode(url)
    if not shortcode:
        raise HTTPException(
            status_code=400,
            detail="Could not recognize this Instagram link. Please use a post, reel, or IGTV link."
        )

    try:
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None, functools.partial(scrape_embed_page, shortcode)
        )
        return result

    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except httpx.RequestError:
        raise HTTPException(
            status_code=502,
            detail="Could not reach Instagram right now. Please try again shortly."
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {str(e)}")
