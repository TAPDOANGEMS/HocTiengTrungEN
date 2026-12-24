#!/usr/bin/env python3
"""
Tự động quét kênh YouTube và cập nhật data/videos.json trên GitHub Pages (v15.9).
- Nhận diện video bài học hằng ngày (Day/Ngày/Bài 1..2190) -> "videos"
- Tự động nhận diện 6 video hướng dẫn & mẹo học ([HD-01]..[HD-06] hoặc [GUIDE-01]..[GUIDE-06]) -> "guides"
- Chế độ 1 (Đầy đủ 100% video): Đặt Secret YOUTUBE_API_KEY + YOUTUBE_CHANNEL_ID.
- Chế độ 2 (RSS công khai miễn phí): Chỉ cần điền channelId trong data/channel_config.json.
"""
import os
import re
import json
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG_PATH = ROOT / "data" / "channel_config.json"
OUT_PATH = ROOT / "data" / "videos.json"

DAY_REGEX = re.compile(r"(?:ngày|ngay|day|bài|bai)\s*0*(\d{1,4})", re.IGNORECASE)
GUIDE_REGEX = re.compile(r"(?:\[?\s*(?:hd|guide)\s*[-_ ]?\s*0*([1-6])\s*\]?)", re.IGNORECASE)
GUIDE_KEYS = {
    "1": ("welcome", "HD01"),
    "2": ("learn", "HD02"),
    "3": ("write_speak", "HD03"),
    "4": ("reverse_fsrs", "HD04"),
    "5": ("pro_tools", "HD05"),
    "6": ("tips", "HD06"),
}

def load_json(path: Path, default: dict) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return dict(default)

def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "GitHubActions-YouTubeSync/15.7"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))

def classify_video(title: str, vid: str, videos: dict, guides: dict):
    if not vid:
        return
    gm = GUIDE_REGEX.search(title or "")
    if gm:
        gnum = gm.group(1)
        if gnum in GUIDE_KEYS:
            gkey, gcode = GUIDE_KEYS[gnum]
            guides[gkey] = {
                "code": gcode,
                "id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "title": title.strip()
            }
            return
    dm = DAY_REGEX.search(title or "")
    if dm:
        day_num = int(dm.group(1))
        if 1 <= day_num <= 2190:
            videos[str(day_num)] = vid

def sync_via_api(api_key: str, channel_id: str, existing: dict):
    videos = dict(existing.get("videos", {}))
    guides = dict(existing.get("guides", {}))
    ch_name = existing.get("channelName", "")
    ch_url = existing.get("channelUrl", f"https://www.youtube.com/channel/{channel_id}?sub_confirmation=1")

    ch_api = "https://www.googleapis.com/youtube/v3/channels?" + urllib.parse.urlencode(
        {"part": "snippet,contentDetails", "id": channel_id, "key": api_key}
    )
    ch_data = fetch_json(ch_api)
    items = ch_data.get("items", [])
    if not items:
        raise RuntimeError(f"Không tìm thấy kênh YouTube với ID: {channel_id}")
    ch = items[0]
    snippet = ch.get("snippet", {})
    ch_name = snippet.get("title") or ch_name
    custom = snippet.get("customUrl", "")
    if custom:
        handle = custom if custom.startswith("@") else f"@{custom}"
        ch_url = f"https://www.youtube.com/{handle}?sub_confirmation=1"
    else:
        ch_url = f"https://www.youtube.com/channel/{channel_id}?sub_confirmation=1"

    uploads_id = ch.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
    if not uploads_id:
        return videos, guides, ch_name, ch_url

    page_token = ""
    for _ in range(50):
        params = {"part": "snippet", "playlistId": uploads_id, "maxResults": 50, "key": api_key}
        if page_token:
            params["pageToken"] = page_token
        pl = fetch_json("https://www.googleapis.com/youtube/v3/playlistItems?" + urllib.parse.urlencode(params))
        for it in pl.get("items", []):
            sn = it.get("snippet", {})
            title = sn.get("title", "")
            vid = sn.get("resourceId", {}).get("videoId", "")
            classify_video(title, vid, videos, guides)
        page_token = pl.get("nextPageToken", "")
        if not page_token:
            break
    return videos, guides, ch_name, ch_url

def sync_via_rss(channel_id: str, existing: dict):
    videos = dict(existing.get("videos", {}))
    guides = dict(existing.get("guides", {}))
    ch_name = existing.get("channelName", "")
    ch_url = existing.get("channelUrl", f"https://www.youtube.com/channel/{channel_id}?sub_confirmation=1")
    rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={urllib.parse.quote(channel_id)}"
    req = urllib.request.Request(rss_url, headers={"User-Agent": "GitHubActions-YouTubeSync/15.7"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        xml_bytes = resp.read()
    root = ET.fromstring(xml_bytes)
    ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    title_el = root.find("atom:title", ns)
    if title_el is not None and title_el.text:
        ch_name = title_el.text.strip()
    for entry in root.findall("atom:entry", ns):
        t_el = entry.find("atom:title", ns)
        v_el = entry.find("yt:videoId", ns)
        if t_el is not None and v_el is not None:
            classify_video(t_el.text or "", (v_el.text or "").strip(), videos, guides)
    return videos, guides, ch_name, ch_url

def main():
    cfg = load_json(CFG_PATH, {})
    existing = load_json(OUT_PATH, {"videos": {}, "guides": {}})
    channel_id = (os.environ.get("YOUTUBE_CHANNEL_ID") or cfg.get("channelId") or "").strip()
    api_key = (os.environ.get("YOUTUBE_API_KEY") or "").strip()

    if not channel_id or "DAN_YOUTUBE_CHANNEL_ID" in channel_id:
        print("Chưa cấu hình YOUTUBE_CHANNEL_ID trong data/channel_config.json -> bỏ qua đồng bộ.")
        return

    if api_key:
        videos, guides, ch_name, ch_url = sync_via_api(api_key, channel_id, existing)
        mode = "YouTube Data API v3"
    else:
        videos, guides, ch_name, ch_url = sync_via_rss(channel_id, existing)
        mode = "YouTube RSS"

    vn_tz = timezone(timedelta(hours=7))
    out = {
        "version": "v15.9",
        "updatedAt": datetime.now(vn_tz).strftime("%Y-%m-%d %H:%M:%S GMT+7"),
        "syncMode": mode,
        "channelId": channel_id,
        "channelName": ch_name or cfg.get("channelName", ""),
        "channelUrl": ch_url or cfg.get("channelUrl", ""),
        "totalVideos": len(videos),
        "totalGuides": len(guides),
        "guides": guides,
        "videos": videos
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK [{mode}]: {len(videos)} bài học + {len(guides)} video hướng dẫn (HD01..HD06).")

if __name__ == "__main__":
    main()
