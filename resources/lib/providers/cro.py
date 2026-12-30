# -*- coding: utf-8 -*-
# resources/lib/providers/cro.py
import html
import json
import re
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote
from urllib.request import Request, urlopen

import xbmc

from ..models import Category, Episode, ProgramItem, Show, Station
from .base import BaseProvider

import os
from concurrent.futures import ThreadPoolExecutor
import xbmcaddon
import xbmcvfs
from .. import czech_sort



_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(raw: Optional[str]) -> str:
    if not raw:
        return ""
    text = _TAG_RE.sub(" ", str(raw))
    text = html.unescape(html.unescape(text))
    return " ".join(text.split()).strip()


class CroProvider(BaseProvider):
    provider_id = "cro"
    API_HOST = "api.mujrozhlas.cz"
    API_BASE = "https://" + API_HOST
    NOW_HOST = "api.rozhlas.cz"
    ICY_CODES = {"radiowave", "d-dur", "jazz"}
    SCHED_HOST = "api.rozhlas.cz"
    TODAY_URL = "https://" + SCHED_HOST + "/data/v2/schedule/today.json"
    NOW_URL = "https://" + SCHED_HOST + "/data/v2/schedule/now.json"

    def __init__(self):
        self._stations_cache: List[Station] = []
        self._stations_cache_ts: float = 0.0
        self._uuid_to_sid: Dict[str, str] = {}
        self._sid_to_uuid: Dict[str, str] = {}

    def _fetch_json(self, path: str) -> dict:
        url = f"{self.API_BASE}/{path.lstrip('/')}"
        req = Request(
            url,
            headers={
                "Accept": "application/vnd.api+json, application/json",
                "User-Agent": "Kodi-CZSK-Radio/1.0",
            },
        )
        with urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    @staticmethod
    def _iso_to_ts(iso_str: Optional[str]) -> int:
        if not iso_str:
            return 0
        try:
            return int(datetime.fromisoformat(iso_str).timestamp())
        except Exception:
            return 0

    @staticmethod
    def _pick_audio_url(audio_links: Optional[list]) -> str:
        if not isinstance(audio_links, list) or not audio_links:
            return ""
        valid = [
            lnk for lnk in audio_links
            if isinstance(lnk, dict) and lnk.get("url")
        ]
        if not valid:
            return ""

        # 1. We prefer direct MP3s
        mp3_links = [lnk for lnk in valid if lnk.get("variant") == "mp3"]
        if mp3_links:
            mp3_links.sort(key=lambda s: int(s.get("bitrate") or 0), reverse=True)
            return mp3_links[0]["url"]

        # 2. Second option is HLS (.m3u8) which Kodi will play natively without DASH demuxer
        hls_links = [
            lnk for lnk in valid
            if lnk.get("variant") == "hls" or ".m3u8" in str(lnk.get("url", ""))
        ]
        if hls_links:
            hls_links.sort(key=lambda s: int(s.get("bitrate") or 0), reverse=True)
            return hls_links[0]["url"]

        # 3. Backup option: if only DASH (.mpd) is available, we convert to playlist.m3u8
        valid.sort(key=lambda s: int(s.get("bitrate") or 0), reverse=True)
        url = str(valid[0]["url"])
        if url.endswith("/manifest.mpd"):
            url = url[:-len("/manifest.mpd")] + "/playlist.m3u8"
        return url

    @staticmethod
    def _build_included_map(payload: dict) -> Dict[Tuple[str, str], dict]:
        inc_map: Dict[Tuple[str, str], dict] = {}
        for inc in payload.get("included") or []:
            if isinstance(inc, dict) and inc.get("type") and inc.get("id"):
                inc_map[(inc["type"], inc["id"])] = inc
        return inc_map

    @staticmethod
    def _extract_image(attrs: dict, rels: dict, inc_map: Dict[Tuple[str, str], dict]) -> str:
        asset = attrs.get("asset")
        if isinstance(asset, dict) and asset.get("url"):
            return asset["url"]
        asset_rel = (rels.get("asset") or {}).get("data")
        if isinstance(asset_rel, dict):
            inc = inc_map.get((asset_rel.get("type", ""), asset_rel.get("id", "")))
            if inc:
                url = (inc.get("attributes") or {}).get("url")
                if url:
                    return url
        return attrs.get("logoIcon") or attrs.get("logo") or ""

    def get_stations(self) -> List[Station]:
        now = time.time()
        if self._stations_cache and (now - self._stations_cache_ts) < 60:
            return list(self._stations_cache)

        payload = self._fetch_json("/stations?page[limit]=100")
        stations: List[Station] = []
        uuid_map: Dict[str, str] = {}
        sid_map: Dict[str, str] = {}

        for item in payload.get("data") or []:
            uuid = item.get("id") or ""
            attrs = item.get("attributes") or {}
            code = attrs.get("code") or ""
            st_type = attrs.get("stationType") or ""

            if st_type not in ("allover", "regional"):
                continue

            links = attrs.get("audioLinks") or []
            settings = xbmcaddon.Addon().getSettings()
            prefer_aac = settings.getBool('prefer_aac')
            aac_direct = []
            if prefer_aac:
                aac_direct = [
                    lnk for lnk in links
                    if lnk.get("variant") == "aac"
                    and lnk.get("linkType") == "directstream"
                    and lnk.get("url")
                ]
            if not aac_direct:
                mp3_direct = [
                    lnk for lnk in links
                    if lnk.get("variant") == "mp3"
                    and lnk.get("linkType") == "directstream"
                    and lnk.get("url")
                ]
                if not mp3_direct:
                    mp3_direct = [
                        lnk for lnk in links
                        if lnk.get("variant") == "mp3" and lnk.get("url")
                    ]
            audio_direct = aac_direct or mp3_direct
            audio_direct.sort(key=lambda s: int(s.get("bitrate") or 0), reverse=True)
            if not audio_direct:
                continue

            station_id = f"cro:{code}"
            asset = attrs.get("asset") or {}
            logo = (
                attrs.get("logoIcon")
                or (asset.get("url") if isinstance(asset, dict) else "")
                or attrs.get("logo")
                or ""
            )
            group = st_type
            if st_type in ("allover", "abroad"):
                group = "allover"
            stations.append(
                Station(
                    id=station_id,
                    provider="cro",
                    group=group,
                    name=attrs.get("shortTitle") or attrs.get("title") or code,
                    stream_url=audio_direct[0]["url"],
                    logo=logo,
                    use_icy=(code in self.ICY_CODES),
                    ad_hoc = attrs.get("isAdHocStream")
                )
            )
            if uuid:
                uuid_map[uuid] = station_id
                sid_map[station_id] = uuid

        self._stations_cache = stations
        self._stations_cache_ts = now
        self._uuid_to_sid = uuid_map
        self._sid_to_uuid = sid_map
        return list(stations)

    def _get_station_uuid(self, station_id: str) -> str:
        if not self._sid_to_uuid:
            self.get_stations()
        if station_id in self._sid_to_uuid:
            return self._sid_to_uuid[station_id]
        raw = station_id.split(":", 1)[-1]
        return self._sid_to_uuid.get(f"cro:{raw}", raw)

    def _fetch_raw_json(self, url: str) -> dict:
        req = Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "Kodi-CZSK-Radio/1.0"},
        )
        with urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get_now_playing(self) -> Dict[str, ProgramItem]:
        now_ts = int(time.time())
        dt_now = datetime.now()
        day_path = dt_now.strftime("%Y/%m/%d")
        day_url = f"https://{self.SCHED_HOST}/data/v2/schedule/day/{day_path}.json"

        try:
            now_payload = self._fetch_raw_json(self.NOW_URL)
            now_data = now_payload.get("data") or {}
        except Exception as e:
            xbmc.log(f"[ČRo & STVR] CRO NOW_URL CHYBA: {e}", xbmc.LOGWARNING)
            now_data = {}

        cache_key = f"cro_day_{day_path}"
        cached = getattr(self, "_sched_cache", None)
        if cached and cached[0] == cache_key and (now_ts - cached[1]) < 300:
            day_data = cached[2]
        else:
            try:
                day_payload = self._fetch_raw_json(day_url)
                day_data = day_payload.get("data") or {}
                if day_data:
                    self._sched_cache = (cache_key, now_ts, day_data)
            except Exception:
                day_data = {}

        result: Dict[str, ProgramItem] = {}
        all_codes = set(now_data.keys()) | set(day_data.keys())

        for code in all_codes:
            curr = None
            now_items = now_data.get(code)
            if isinstance(now_items, list) and now_items:
                curr = now_items[0]

            day_parsed = []
            for it in (day_data.get(code) or []):
                s_ts = self._iso_to_ts(it.get("since"))
                e_ts = self._iso_to_ts(it.get("till"))
                if s_ts > 0 and e_ts > s_ts:
                    day_parsed.append((s_ts, e_ts, it))
            day_parsed.sort(key=lambda x: x[0])

            if not curr and day_parsed:
                for s_ts, e_ts, it in day_parsed:
                    if s_ts <= now_ts < e_ts or 0 <= (s_ts - now_ts) <= 900:
                        curr = it
                        break

            if not curr:
                continue

            title = curr.get("title") or ""
            if not title:
                continue

            s_ts = self._iso_to_ts(curr.get("since"))
            e_ts = self._iso_to_ts(curr.get("till"))
            desc = (curr.get("description") or "").strip()

            next_info = ""
            min_future_start = max(now_ts, e_ts - 60) if e_ts > 0 else now_ts
            for n_start, _, nxt in day_parsed:
                if n_start >= min_future_start and (nxt.get("title") or "") != title:
                    n_hhmm = datetime.fromtimestamp(n_start).strftime("%H:%M")
                    next_info = f"Následuje {n_hhmm}: {nxt['title']}"
                    break

            edition = curr.get("edition")
            image_url = edition.get("asset") if isinstance(edition, dict) else None
            station_id = f"cro:{code}"

            result[station_id] = ProgramItem(
                station_id=station_id,
                title=title,
                description=desc,
                next_info=next_info,
                start_ts=s_ts,
                end_ts=e_ts,
                image=image_url,
            )

        return result

    def get_schedule_day(self, target_date):
        """Returns a dictionary {station_code: [program_items]} for the specified datetime.date object."""
        base = "https://" + "api.rozhlas.cz"
        path = f"/data/v2/schedule/day/{target_date.year}/{target_date.month:02d}/{target_date.day:02d}.json"
        try:
            req = Request(base + path, headers={"User-Agent": "Kodi-CZSK-Radio/0.0.1"})
            with urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data and isinstance(data.get("data"), dict):
                return data["data"]
        except Exception:
            pass
        return {}


    # ------------------------------------------------------------------
    # ARCHIVE: Categories, Shows and Episodes
    # ------------------------------------------------------------------

    def get_categories(self) -> List[Category]:
        """Retrieves a list of topics from the mujRozhlas API (/topics)."""
        categories: List[Category] = []
        seen_names = set()

        try:
            payload = self._fetch_json("/topics?page[limit]=100")
            items = payload.get("data") or []
            inc_map = self._build_included_map(payload)
            for item in items:
                uuid = item.get("id") or ""
                attrs = item.get("attributes") or {}
                rels = item.get("relationships") or {}
                title = (attrs.get("title") or attrs.get("name") or "").strip()
                norm_name = title.lower()
                if not uuid or not title or norm_name in seen_names:
                    continue
                seen_names.add(norm_name)
                categories.append(
                    Category(
                        id=f"cro:top:{uuid}",
                        provider="cro",
                        name=title,
                        slug=attrs.get("slug") or uuid,
                        image=self._extract_image(attrs, rels, inc_map),
                    )
                )
        except Exception as e:
            xbmc.log(f"[ČRo & STVR] CRO get_categories (/topics) chyba: {e}", xbmc.LOGWARNING)

        categories.sort(key=lambda c: czech_sort.key(c.name))
        return categories


    def _parse_shows_list(self, items: list, inc_map: Dict[Tuple[str, str], dict]) -> List[Show]:
        shows: List[Show] = []
        seen_uuids = set()
        for item in items:
            if not isinstance(item, dict) or item.get("type") != "show":
                continue
            uuid = item.get("id") or ""
            attrs = item.get("attributes") or {}
            rels = item.get("relationships") or {}
            title = (attrs.get("title") or "").strip()
            if not uuid or not title or uuid in seen_uuids:
                continue
            seen_uuids.add(uuid)

            desc = _clean_text(attrs.get("description") or attrs.get("shortDescription"))
            image = self._extract_image(attrs, rels, inc_map)

            station_names: List[str] = []
            st_data = (rels.get("stations") or {}).get("data")
            if isinstance(st_data, list):
                for st_ref in st_data:
                    inc = inc_map.get((st_ref.get("type", ""), st_ref.get("id", "")))
                    if inc:
                        st_attrs = inc.get("attributes") or {}
                        st_title = st_attrs.get("shortTitle") or st_attrs.get("title")
                        if st_title and st_title not in station_names:
                            station_names.append(st_title)

            shows.append(
                Show(
                    id=f"cro:{uuid}",
                    provider="cro",
                    title=title,
                    description=desc,
                    image=image,
                    station_name=", ".join(station_names),
                    slug=uuid,
                )
            )
        return shows

    def _parse_shows_payload(self, payload: dict) -> List[Show]:
        inc_map = self._build_included_map(payload)
        return self._parse_shows_list(payload.get("data") or [], inc_map)

    def get_shows(
        self,
        station_id: Optional[str] = None,
        category_id: Optional[str] = None,
        page: int = 1,
        limit: int = 50,
    ) -> Tuple[List[Show], bool]:
        """Returns (show_list, has_more) for CRo."""
        offset = max(0, (page - 1) * limit)
        params = f"page[limit]={limit}&page[offset]={offset}&include=stations,asset&sort=title"

        if station_id:
            st_uuid = self._get_station_uuid(station_id)
            try:
                payload = self._fetch_json(f"/stations/{quote(st_uuid)}/shows?{params}")
                shows = self._parse_shows_payload(payload)
                links = payload.get("links") or {}
                has_more = bool(links.get("next")) or len(shows) >= limit
                return shows, has_more
            except Exception as e:
                xbmc.log(f"[ČRo & STVR] CRO get_shows station chyba: {e}", xbmc.LOGWARNING)
                return [], False

        if category_id:
            parts = category_id.split(":")
            cat_uuid = parts[-1]
            try:
                payload = self._fetch_json(f"/categories/{quote(cat_uuid)}/shows?{params}")
                shows = self._parse_shows_payload(payload)
                links = payload.get("links") or {}
                has_more = bool(links.get("next")) or len(shows) >= limit
                return shows, has_more
            except Exception as e:
                xbmc.log(f"[ČRo & STVR] CRO get_shows category chyba: {e}", xbmc.LOGWARNING)
                return [], False

        # All ČRo programs - we will use the already sorted cache in Czech
        try:
            all_shows = self._get_all_shows_cached()
            page_shows = all_shows[offset:offset + limit]
            has_more = (offset + limit) < len(all_shows)
            return page_shows, has_more
        except Exception as e:
            xbmc.log(f"[ČRo & STVR] CRO get_shows all chyba: {e}", xbmc.LOGWARNING)
            return [], False

    def get_episodes(
        self,
        show_id: str,
        sort: str = "desc",
        page: int = 1,
        limit: int = 50,
    ) -> Tuple[List[Episode], bool]:
        """Returns (list_episode, has_more) for a show, topic or CRo category."""
        offset = max(0, (page - 1) * limit)
        sort_param = "since" if sort == "asc" else "-since"
        is_group_feed = False

        if show_id.startswith("cro:top:"):
            topic_uuid = show_id.split(":", 2)[-1]
            path = (
                f"/topics/{quote(topic_uuid)}/episodes"
                f"?page[limit]={limit}&page[offset]={offset}&sort={sort_param}&include=show,asset"
            )
            is_group_feed = True
        elif show_id.startswith("cro:cat:"):
            cat_uuid = show_id.split(":", 2)[-1]
            path = (
                f"/categories/{quote(cat_uuid)}/episodes"
                f"?page[limit]={limit}&page[offset]={offset}&sort={sort_param}&include=show,asset"
            )
            is_group_feed = True
        else:
            show_uuid = show_id.split(":", 1)[-1]
            path = (
                f"/shows/{quote(show_uuid)}/episodes"
                f"?page[limit]={limit}&page[offset]={offset}&sort={sort_param}&include=show,asset"
            )

        try:
            payload = self._fetch_json(path)
            inc_map = self._build_included_map(payload)
            episodes: List[Episode] = []

            for item in payload.get("data") or []:
                ep_uuid = item.get("id") or ""
                attrs = item.get("attributes") or {}
                part = attrs.get("part") or 0
                mirrored = attrs.get("mirroredSerial") or {}
                total_parts = mirrored.get("totalParts") or 0
                rels = item.get("relationships") or {}
                title = (attrs.get("title") or "").strip()
                if not ep_uuid or not title:
                    continue

                audio_url = self._pick_audio_url(attrs.get("audioLinks"))
                if not audio_url:
                    continue

                desc = _clean_text(attrs.get("description") or attrs.get("shortDescription"))
                duration = int(attrs.get("duration") or 0)
                published_at = attrs.get("since") or attrs.get("publishedSince") or ""
                image = self._extract_image(attrs, rels, inc_map)

                show_title = (attrs.get("showTitle") or "").strip()
                if not show_title and isinstance(attrs.get("mirroredShow"), dict):
                    show_title = (attrs["mirroredShow"].get("title") or "").strip()

                show_ref = (rels.get("show") or {}).get("data")
                if isinstance(show_ref, dict):
                    inc_show = inc_map.get((show_ref.get("type", ""), show_ref.get("id", "")))
                    if inc_show:
                        show_attrs = inc_show.get("attributes") or {}
                        if not show_title:
                            show_title = (show_attrs.get("title") or "").strip()
                        if not image:
                            image = self._extract_image(show_attrs, inc_show.get("relationships") or {}, inc_map)

                # For topics, we'll also display the show name in the episode title if it's not part of the episode title
                display_title = title
                if is_group_feed and show_id.startswith("cro:top:") and show_title and show_title.lower() not in title.lower():
                    display_title = f"{show_title}: {title}"

                episodes.append(
                    Episode(
                        id=f"cro:{ep_uuid}",
                        provider="cro",
                        show_id=show_id,
                        title=display_title,
                        description=desc,
                        audio_url=audio_url,
                        duration=duration,
                        published_at=published_at,
                        image=image,
                        show_title=show_title,
                        part = part,
                        total_parts = total_parts,
                    )
                )

            links = payload.get("links") or {}
            has_more = bool(links.get("next")) or len(episodes) >= limit
            return episodes, has_more
        except Exception as e:
            xbmc.log(f"[ČRo & STVR] CRO get_episodes ({path}) chyba: {e}", xbmc.LOGWARNING)
            return [], False

    def _parse_episodes_payload(self, payload: dict, show_id_override: str = "", is_group_feed: bool = False) -> List[Episode]:
        inc_map = self._build_included_map(payload)
        episodes: List[Episode] = []

        for item in payload.get("data") or []:
            ep_uuid = item.get("id") or ""
            attrs = item.get("attributes") or {}
            rels = item.get("relationships") or {}
            title = (attrs.get("title") or "").strip()
            if not ep_uuid or not title:
                continue

            audio_url = self._pick_audio_url(attrs.get("audioLinks"))
            if not audio_url:
                continue

            desc = _clean_text(attrs.get("description") or attrs.get("shortDescription"))
            duration = int(attrs.get("duration") or 0)
            published_at = attrs.get("since") or attrs.get("publishedSince") or ""
            part = attrs.get("part") or 0
            mirrored = attrs.get("mirroredSerial") or {}
            total_parts = mirrored.get("totalParts") or 0
            image = self._extract_image(attrs, rels, inc_map)

            show_title = (attrs.get("showTitle") or "").strip()
            if not show_title and isinstance(attrs.get("mirroredShow"), dict):
                show_title = (attrs["mirroredShow"].get("title") or "").strip()

            resolved_show_id = show_id_override
            show_ref = (rels.get("show") or {}).get("data")
            if isinstance(show_ref, dict):
                s_uuid = show_ref.get("id") or ""
                if s_uuid and not resolved_show_id:
                    resolved_show_id = f"cro:{s_uuid}"
                inc_show = inc_map.get((show_ref.get("type", ""), s_uuid))
                if inc_show:
                    show_attrs = inc_show.get("attributes") or {}
                    if not show_title:
                        show_title = (show_attrs.get("title") or "").strip()
                    if not image:
                        image = self._extract_image(show_attrs, inc_show.get("relationships") or {}, inc_map)

            display_title = title
            if is_group_feed and show_title and show_title.lower() not in title.lower():
                display_title = f"{show_title}: {title}"

            episodes.append(
                Episode(
                    id=f"cro:{ep_uuid}",
                    provider="cro",
                    show_id=resolved_show_id,
                    title=display_title,
                    description=desc,
                    audio_url=audio_url,
                    duration=duration,
                    published_at=published_at,
                    image=image,
                    show_title=show_title,
                    part = part,
                    total_parts = total_parts,
                )
            )
        return episodes

    def search(
        self,
        query: str,
        limit: int = 25,
    ) -> Tuple[List[Show], List[Episode]]:
        """Searches for programs and episodes in the CRo archive."""
        q = quote(query.strip())
        if not q:
            return [], []

        shows: List[Show] = []
        for flt in (f"filter[fulltext]={q}", f"filter[title]={q}"):
            try:
                payload = self._fetch_json(f"/shows?{flt}&page[limit]={limit}&include=stations,asset")
                shows = self._parse_shows_payload(payload)
                if shows:
                    break
            except Exception as e:
                xbmc.log(f"[ČRo & STVR] CRO search shows ({flt}) chyba: {e}", xbmc.LOGWARNING)

        episodes: List[Episode] = []
        for flt in (f"filter[fulltext]={q}", f"filter[title]={q}"):
            try:
                payload = self._fetch_json(f"/episodes?{flt}&page[limit]={limit}&sort=-since&include=show,asset")
                episodes = self._parse_episodes_payload(payload, is_group_feed=True)
                if episodes:
                    break
            except Exception as e:
                xbmc.log(f"[ČRo & STVR] CRO search episodes ({flt}) chyba: {e}", xbmc.LOGWARNING)

        return shows, episodes

    def _get_all_shows_cached(self) -> List[Show]:
        addon = xbmcaddon.Addon()
        profile_dir = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
        if not os.path.exists(profile_dir):
            os.makedirs(profile_dir, exist_ok=True)
        cache_path = os.path.join(profile_dir, "cro_shows_cache.json")

        now = time.time()
        if os.path.exists(cache_path) and (now - os.path.getmtime(cache_path)) < 21600:
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    raw_list = json.load(f)
                if isinstance(raw_list, list) and raw_list:
                    return [Show(**item) for item in raw_list]
            except Exception:
                pass

        # We load the first page (100 items) and find out the total number according to the links/meta
        first_payload = self._fetch_json("/shows?page[limit]=100&page[offset]=0&include=stations,asset&sort=title")
        all_shows = self._parse_shows_payload(first_payload)

        meta = first_payload.get("meta") or {}
        total = int(meta.get("total") or meta.get("count") or 0)
        offsets = list(range(100, total, 100)) if total > 100 else list(range(100, 1500, 100))

        def _fetch_offset(off: int) -> List[Show]:
            try:
                p = self._fetch_json(f"/shows?page[limit]=100&page[offset]={off}&include=stations,asset&sort=title")
                return self._parse_shows_payload(p)
            except Exception:
                return []

        if offsets:
            with ThreadPoolExecutor(max_workers=5) as pool:
                for batch in pool.map(_fetch_offset, offsets):
                    all_shows.extend(batch)

        # Deduplication and Czech alphabetical sorting
        unique_map: Dict[str, Show] = {}
        for sh in all_shows:
            if sh.id not in unique_map:
                unique_map[sh.id] = sh

        sorted_shows = sorted(unique_map.values(), key=lambda s: czech_sort.key(s.title))

        if sorted_shows:
            try:
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump([s.__dict__ for s in sorted_shows], f, ensure_ascii=False)
            except Exception:
                pass

        return sorted_shows

    def get_shows_by_letter(self, letter: str) -> List[Show]:
        """Returns a list of ČRo programs starting with the given letter."""
        all_shows = self._get_all_shows_cached()
        return [sh for sh in all_shows if czech_sort.matches_initial(sh.title, letter)]
