# -*- coding: utf-8 -*-
# resources/lib/providers/stvr.py
import html
import json
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote
from urllib.request import Request, urlopen

import xbmc

from ..models import Category, Episode, ProgramItem, Show, Station
from .base import BaseProvider

import unicodedata
from .. import czech_sort


_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(raw: Optional[str]) -> str:
    if not raw:
        return ""
    text = _TAG_RE.sub(" ", str(raw))
    text = html.unescape(html.unescape(text))
    return " ".join(text.split()).strip()


def _pick_jpg_image(*candidates: Optional[str]) -> str:
    """Selects the first valid non-SVG image URL (Kodi doesn't natively render SVG)."""
    for url in candidates:
        if isinstance(url, str) and url.strip():
            clean = url.strip()
            if not clean.lower().endswith(".svg"):
                return clean
    return ""


class StvrProvider(BaseProvider):
    provider_id = "stvr"
    API_HOST = "api-audio.stvr.sk"
    API_BASE = "https://" + API_HOST + "/api"
    ICY_SLUGS = {"radio-devin", "radio-fm", "radio-junior"}

    def __init__(self):
        self._stations_cache: List[Station] = []
        self._stations_cache_ts: float = 0.0
        self._api_id_map: Dict[str, int] = {}       # station.id -> numeric radio id (1..10)
        self._program_ids: List[str] = []           # station.id s has_program == True
        self._categories_cache: List[Category] = []

    def _fetch_json(self, path: str) -> dict:
        url = f"{self.API_BASE}/{path.lstrip('/')}"
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "Kodi-CZSK-Radio/1.0",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    @staticmethod
    def _iso_to_ts(iso_str: Optional[str]) -> int:
        if not iso_str:
            return 0
        try:
            return int(datetime.fromisoformat(iso_str).timestamp())
        except Exception:
            return 0

    def get_stations(self) -> List[Station]:
        now = time.time()
        if self._stations_cache and (now - self._stations_cache_ts) < 3600:
            return list(self._stations_cache)

        payload = self._fetch_json("/radios")
        stations: List[Station] = []
        id_map: Dict[str, int] = {}
        prog_ids: List[str] = []

        for item in payload.get("data", []):
            slug = item.get("slug") or ""
            num_id = item.get("id")
            if not slug or num_id is None:
                continue

            station_id = f"stvr:{slug}"
            logo = item.get("logo_with_background_url") or item.get("logo_url") or ""

            stations.append(
                Station(
                    id=station_id,
                    provider="stvr",
                    group="stvr",
                    name=item.get("name", slug),
                    stream_url=item.get("stream_url", ""),
                    logo=logo,
                    use_icy=(slug in self.ICY_SLUGS),
                )
            )
            id_map[station_id] = int(num_id)
            if item.get("has_program"):
                prog_ids.append(station_id)

        self._stations_cache = stations
        self._stations_cache_ts = now
        self._api_id_map = id_map
        self._program_ids = prog_ids
        return list(stations)

    def _fetch_single_current(self, station_id: str) -> Optional[ProgramItem]:
        num_id = self._api_id_map.get(station_id)
        if not num_id:
            return None

        now_ts = int(time.time())
        today_str = datetime.now().strftime("%Y-%m-%d")

        for path in (f"/radios/{num_id}/program", f"/radios/{num_id}/program?filter[date]={today_str}"):
            try:
                payload = self._fetch_json(path)
                raw_items = payload.get("data") or []
                if not raw_items:
                    continue

                items = []
                for it in raw_items:
                    s_ts = self._iso_to_ts(it.get("datetime_start"))
                    e_ts = self._iso_to_ts(it.get("datetime_stop"))
                    cat = (it.get("category") or "").lower()
                    if s_ts > 0 and e_ts > s_ts and "začiatok" not in cat:
                        items.append((s_ts, e_ts, it))

                items.sort(key=lambda x: x[0])

                match_idx = -1
                for idx, (s_ts, e_ts, _) in enumerate(items):
                    if s_ts <= now_ts < e_ts:
                        match_idx = idx
                        break

                if match_idx == -1:
                    for idx, (s_ts, e_ts, _) in enumerate(items):
                        if 0 <= (s_ts - now_ts) <= 300:
                            match_idx = idx
                            break

                if match_idx != -1:
                    start_ts, end_ts, curr = items[match_idx]
                    title = curr.get("name") or ""
                    if title:
                        desc = (curr.get("synopsis") or curr.get("description") or "").strip()
                        next_info = ""
                        min_future = max(now_ts, end_ts - 60)
                        for n_start, _, nxt in items:
                            if n_start >= min_future and (nxt.get("name") or "") != title:
                                n_hhmm = datetime.fromtimestamp(n_start).strftime("%H:%M")
                                next_info = f"Nasleduje {n_hhmm}: {nxt['name']}"
                                break

                        images = curr.get("images") or []
                        image_url = images[0].get("url") if images else None

                        return ProgramItem(
                            station_id=station_id,
                            title=title,
                            description=desc,
                            next_info=next_info,
                            start_ts=start_ts,
                            end_ts=end_ts,
                            image=image_url,
                        )
                if items:
                    break
            except Exception:
                continue

        try:
            payload = self._fetch_json(f"/radios/{num_id}/current-program")
            data = payload.get("data") or {}
            curr = data.get("current") or {}
            nxt = data.get("next") or {}

            title = curr.get("name") or ""
            if not title:
                return None

            start_ts = self._iso_to_ts(curr.get("datetime_start"))
            stop_ts = self._iso_to_ts(curr.get("datetime_stop"))
            next_start_ts = self._iso_to_ts(nxt.get("datetime_start"))
            end_ts = stop_ts if stop_ts > start_ts else next_start_ts

            if start_ts > now_ts + 300:
                n_hhmm = datetime.fromtimestamp(start_ts).strftime("%H:%M")
                return ProgramItem(
                    station_id=station_id,
                    title="Nočné vysielanie",
                    description="",
                    next_info=f"Nasleduje {n_hhmm}: {title}",
                    start_ts=0,
                    end_ts=start_ts,
                    image=None,
                )

            if end_ts <= now_ts:
                end_ts = now_ts + 60

            desc = (curr.get("synopsis") or curr.get("description") or "").strip()
            next_info = ""
            if nxt.get("name"):
                n_time = (nxt.get("datetime_start") or "")[11:16]
                next_info = f"Nasleduje {n_time}: {nxt['name']}".strip()

            images = curr.get("images") or []
            image_url = images[0].get("url") if images else None

            return ProgramItem(
                station_id=station_id,
                title=title,
                description=desc,
                next_info=next_info,
                start_ts=start_ts,
                end_ts=end_ts,
                image=image_url,
            )
        except Exception as e:
            xbmc.log(f"[ČRo & STVR] STVR current-program CHYBA ({station_id}): {e}", xbmc.LOGWARNING)
            return None

    def get_now_playing(self) -> Dict[str, ProgramItem]:
        if not self._api_id_map:
            self.get_stations()

        result: Dict[str, ProgramItem] = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {
                pool.submit(self._fetch_single_current, sid): sid
                for sid in self._program_ids
            }
            for fut, sid in futures.items():
                item = fut.result()
                if item:
                    result[sid] = item
        return result

    def get_schedule_day(self, station_id, target_date):
        """Returns a list of program items for the given STVR station and datetime.date."""
        if station_id == "stvr:zelena-vlna":
            return []

        if not self._api_id_map:
            self.get_stations()

        slug = station_id.split(":", 1)[1] if ":" in station_id else station_id
        num_id = self._api_id_map.get(station_id) or self._api_id_map.get(slug)
        if not num_id:
            xbmc.log(f"[ČRo & STVR] STVR missing num_id for {station_id}, map={self._api_id_map}", xbmc.LOGWARNING)
            return []

        date_str = target_date.strftime("%Y-%m-%d")
        base = "https://" + "api-audio.stvr.sk"
        path = f"/api/radios/{num_id}/program?filter[date]={date_str}"
        try:
            req = Request(
                base + path,
                headers={
                    "User-Agent": "Kodi-CZSK-Radio/0.0.1",
                    "Accept": "application/json",
                },
            )
            with urlopen(req, timeout=8) as resp:
                raw = resp.read().decode("utf-8")
                data = json.loads(raw)
            items = data.get("data") if isinstance(data, dict) else None
            if isinstance(items, list):
                return items
        except Exception as e:
            xbmc.log(f"[ČRo & STVR] STVR error ({station_id}, {date_str}): {e}", xbmc.LOGWARNING)
        return []

    # ------------------------------------------------------------------
    # ARCHIVE: Categories, Shows and Episodes (Step 3)
    # ------------------------------------------------------------------

    def get_categories(self) -> List[Category]:
        """Retrieves all podcast categories from /api/podcast-categories (all pages)."""
        if self._categories_cache:
            return list(self._categories_cache)

        categories: List[Category] = []
        seen_slugs = set()
        page = 1
        last_page = 1

        while page <= last_page and page <= 10:
            try:
                payload = self._fetch_json(f"/podcast-categories?page={page}")
                meta = payload.get("meta") or {}
                last_page = int(meta.get("last_page") or 1)

                for item in payload.get("data") or []:
                    slug = (item.get("slug") or "").strip()
                    name = (item.get("name") or item.get("display_title") or "").strip()
                    if not slug or not name or slug in seen_slugs:
                        continue
                    seen_slugs.add(slug)
                    imgs = item.get("images") or []
                    first_img = imgs[0] if isinstance(imgs, list) and imgs else ""
                    image = _pick_jpg_image(first_img, item.get("icon_url"))
                    categories.append(
                        Category(
                            id=f"stvr:{slug}",
                            provider="stvr",
                            name=name,
                            slug=slug,
                            image=image,
                        )
                    )
                page += 1
            except Exception as e:
                xbmc.log(f"[ČRo & STVR] STVR get_categories (page {page}) chyba: {e}", xbmc.LOGWARNING)
                break

        categories.sort(key=lambda c: czech_sort.key(c.name))
        if categories:
            self._categories_cache = categories
        return list(categories)

    @staticmethod
    def _parse_stvr_podcast_item(item: dict, default_station: str = "") -> Optional[Show]:
        slug = (item.get("slug") or "").strip()
        title = (item.get("name") or "").strip()
        if not slug or not title:
            return None

        desc = _clean_text(item.get("description") or item.get("perex"))
        image = _pick_jpg_image(
            item.get("small_thumbnail"),
            item.get("big_thumbnail"),
            item.get("image"),
        )
        source = item.get("source")
        station_name = ""
        if isinstance(source, dict):
            station_name = (source.get("name") or "").strip()
        if not station_name:
            station_name = default_station

        return Show(
            id=f"stvr:{slug}",
            provider="stvr",
            title=title,
            description=desc,
            image=image,
            station_name=station_name,
            slug=slug,
        )

    def _extract_shows_from_page(self, page_path: str, default_station: str = "") -> List[Show]:
        payload = self._fetch_json(page_path)
        data = payload.get("data") or {}
        blocks = data.get("content_blocks") or []

        raw_podcasts: List[dict] = []
        # We prefer a block with all shows (category_all_podcasts / source_all_podcasts, etc.)
        for block in blocks:
            b_type = block.get("type") or ""
            content = block.get("content") or {}
            if b_type.endswith("_all_podcasts") and isinstance(content.get("podcasts"), list):
                raw_podcasts = content["podcasts"]
                break

        # Backup pass through any block containing the list of podcasts
        if not raw_podcasts:
            for block in blocks:
                content = block.get("content") or {}
                if isinstance(content.get("podcasts"), list) and content["podcasts"]:
                    raw_podcasts.extend(content["podcasts"])

        shows: List[Show] = []
        seen_slugs = set()
        for p in raw_podcasts:
            show = self._parse_stvr_podcast_item(p, default_station=default_station)
            if show and show.slug not in seen_slugs:
                seen_slugs.add(show.slug)
                shows.append(show)
        shows.sort(key=lambda s: czech_sort.key(s.title))
        return shows

    def get_shows(
        self,
        station_id: Optional[str] = None,
        category_id: Optional[str] = None,
        page: int = 1,
        limit: int = 50,
    ) -> Tuple[List[Show], bool]:
        """Returns (show_list, has_more) for STVR."""
        if category_id:
            cat_slug = category_id.split(":", 1)[-1]
            try:
                shows = self._extract_shows_from_page(f"/pages/kategoria-podcastu/{quote(cat_slug)}")
                return shows, False
            except Exception as e:
                xbmc.log(f"[ČRo & STVR] STVR get_shows category ({cat_slug}) chyba: {e}", xbmc.LOGWARNING)
                return [], False

        if station_id:
            st_slug = station_id.split(":", 1)[-1]
            st_name = ""
            for st in self.get_stations():
                if st.id == station_id or st.id.endswith(f":{st_slug}"):
                    st_name = st.name
                    break
            try:
                shows = self._extract_shows_from_page(
                    f"/pages/zdroj-podcastu/{quote(st_slug)}",
                    default_station=st_name,
                )
                return shows, False
            except Exception as e:
                xbmc.log(f"[ČRo & STVR] STVR get_shows station ({st_slug}) chyba: {e}", xbmc.LOGWARNING)
                return [], False

        # All STVR shows: we'll try a direct paginated endpoint /podcasts
        try:
            payload = self._fetch_json(f"/podcasts?page={page}")
            items = payload.get("data") or []
            if isinstance(items, list) and items:
                shows: List[Show] = []
                for it in items:
                    show = self._parse_stvr_podcast_item(it)
                    if show:
                        shows.append(show)
                meta = payload.get("meta") or {}
                curr_p = int(meta.get("current_page") or page)
                last_p = int(meta.get("last_page") or curr_p)
                return shows, (curr_p < last_p)
        except Exception as e:
            xbmc.log(f"[ČRo & STVR] STVR /podcasts fallback: {e}", xbmc.LOGDEBUG)

        # Backup: compilation of unique programs from all categories
        all_shows: List[Show] = []
        seen_slugs = set()
        for cat in self.get_categories():
            try:
                cat_shows = self._extract_shows_from_page(f"/pages/kategoria-podcastu/{quote(cat.slug)}")
                for sh in cat_shows:
                    if sh.slug not in seen_slugs:
                        seen_slugs.add(sh.slug)
                        all_shows.append(sh)
            except Exception:
                continue
        all_shows.sort(key=lambda s: czech_sort.key(s.title))
        return all_shows, False

    def _parse_stvr_episodes_page(self, show_slug: str, page: int) -> Tuple[List[Episode], bool, int]:
        payload = self._fetch_json(f"/pages/podcast/{quote(show_slug)}?page={page}")
        data = payload.get("data") or {}
        blocks = data.get("content_blocks") or []

        show_title = (data.get("name") or "").strip()
        fallback_image = _pick_jpg_image(data.get("meta_image"))

        episodes: List[Episode] = []
        has_more = False
        last_page = page

        for block in blocks:
            if block.get("type") != "podcast_detail_episodes":
                continue
            content = block.get("content") or {}
            if content.get("podcast_title"):
                show_title = content["podcast_title"].strip()

            pagination = content.get("pagination") or {}
            has_more = bool(pagination.get("has_more_pages"))
            last_page = int(pagination.get("last_page") or page)

            for ep in content.get("episodes") or []:
                ep_id = ep.get("id")
                title = (ep.get("name") or "").strip()
                audio_url = (ep.get("audio_url") or "").strip()
                if not ep_id or not title or not audio_url:
                    continue

                desc = _clean_text(ep.get("description") or ep.get("perex"))
                duration = int(ep.get("duration_seconds") or 0)
                published_at = ep.get("published_at") or ep.get("created_at") or ""
                image = _pick_jpg_image(
                    ep.get("thumbnail"),
                    ep.get("small_thumbnail"),
                    ep.get("big_thumbnail"),
                    fallback_image,
                )

                episodes.append(
                    Episode(
                        id=f"stvr:{ep_id}",
                        provider="stvr",
                        show_id=f"stvr:{show_slug}",
                        title=title,
                        description=desc,
                        audio_url=audio_url,
                        duration=duration,
                        published_at=published_at,
                        image=image,
                        show_title=show_title,
                    )
                )
            break

        return episodes, has_more, last_page

    def get_episodes(
        self,
        show_id: str,
        sort: str = "desc",
        page: int = 1,
        limit: int = 50,
    ) -> Tuple[List[Episode], bool]:
        """Returns (episode_list, has_more) for show STVR."""
        show_slug = show_id.split(":", 1)[-1]
        try:
            episodes, has_more, last_page = self._parse_stvr_episodes_page(show_slug, page)

            max_fetch_page = last_page if sort == "asc" else min(last_page, page + 4)
            next_p = page + 1
            while next_p <= max_fetch_page and next_p <= 20:
                more_eps, has_more, _ = self._parse_stvr_episodes_page(show_slug, next_p)
                if not more_eps:
                    break
                episodes.extend(more_eps)
                next_p += 1

            if sort == "asc":
                episodes.reverse()
                has_more = False

            return episodes, has_more
        except Exception as e:
            xbmc.log(f"[ČRo & STVR] STVR get_episodes ({show_slug}) chyba: {e}", xbmc.LOGWARNING)
            return [], False

    def search(
        self,
        query: str,
        limit: int = 25,
    ) -> Tuple[List[Show], List[Episode]]:
        """Searches for shows and episodes in the STVR archive via /api/search."""
        clean_q = query.strip()
        if len(clean_q) < 3:
            return [], []

        path = (
            f"/search?filter[search]={quote(clean_q)}"
            f"&podcasts_per_page={limit}&episodes_per_page={limit}"
        )
        try:
            payload = self._fetch_json(path)
            data = payload.get("data") or {}

            shows: List[Show] = []
            for p in data.get("podcasts") or []:
                sh = self._parse_stvr_podcast_item(p)
                if sh:
                    shows.append(sh)

            episodes: List[Episode] = []
            for ep in data.get("episodes") or []:
                ep_id = ep.get("id")
                title = (ep.get("name") or "").strip()
                audio_url = (ep.get("audio_url") or "").strip()
                if not ep_id or not title or not audio_url:
                    continue

                pod = ep.get("podcast") if isinstance(ep.get("podcast"), dict) else {}
                show_slug = (pod.get("slug") or "").strip()
                show_title = (ep.get("podcast_name") or pod.get("name") or "").strip()
                desc = _clean_text(ep.get("description") or ep.get("perex"))
                duration = int(ep.get("duration_seconds") or 0)
                published_at = ep.get("published_at") or ep.get("created_at") or ""
                image = _pick_jpg_image(
                    ep.get("thumbnail"),
                    ep.get("small_thumbnail"),
                    ep.get("big_thumbnail"),
                    pod.get("small_thumbnail"),
                    pod.get("big_thumbnail"),
                )

                display_title = title
                if show_title and show_title.lower() not in title.lower():
                    display_title = f"{show_title}: {title}"

                episodes.append(
                    Episode(
                        id=f"stvr:{ep_id}",
                        provider="stvr",
                        show_id=f"stvr:{show_slug}" if show_slug else "",
                        title=display_title,
                        description=desc,
                        audio_url=audio_url,
                        duration=duration,
                        published_at=published_at,
                        image=image,
                        show_title=show_title,
                    )
                )

            return shows, episodes
        except Exception as e:
            xbmc.log(f"[ČRo & STVR] STVR search ({clean_q}) chyba: {e}", xbmc.LOGWARNING)
            return [], []

    def get_shows_by_letter(self, letter: str) -> List[Show]:
        """Returns a list of STVR podcasts starting with the given letter."""
        clean_letter = (letter or "").strip()
        if not clean_letter:
            return []

        if clean_letter == "0-9":
            api_letter = "0-9"
        else:
            api_letter = unicodedata.normalize("NFKD", clean_letter.lower())[0]

        shows: List[Show] = []
        seen_slugs = set()
        page = 1
        last_page = 1

        while page <= last_page and page <= 10:
            path = (
                f"/search?filter[letter]={quote(api_letter)}"
                f"&filter[collection]=podcast&podcasts_page={page}&podcasts_per_page=100"
            )
            try:
                payload = self._fetch_json(path)
                data = payload.get("data") or {}
                pag = data.get("podcasts_pagination") or {}
                meta = pag.get("meta") or {}
                last_page = int(meta.get("last_page") or 1)

                for p in data.get("podcasts") or []:
                    sh = self._parse_stvr_podcast_item(p)
                    if sh and sh.slug not in seen_slugs:
                        seen_slugs.add(sh.slug)
                        if czech_sort.matches_initial(sh.title, clean_letter):
                            shows.append(sh)
                page += 1
            except Exception as e:
                xbmc.log(f"[ČRo & STVR] STVR get_shows_by_letter ({clean_letter}) chyba: {e}", xbmc.LOGWARNING)
                break

        shows.sort(key=lambda s: czech_sort.key(s.title))
        return shows
