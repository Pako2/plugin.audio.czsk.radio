# -*- coding: utf-8 -*-
# resources/plugin.py

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from functools import lru_cache
from urllib.parse import parse_qsl, quote, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from resources.lib import czech_sort, favorites_db, pvr_gen
from resources.lib.providers.cro import CroProvider
from resources.lib.providers.stvr import StvrProvider
from resources.lib.stations_filter import (
    filter_visible_stations,
    hide_station,
    hide_adhoc,
    open_station_selector,
    get_hidden_station_ids,
)
from PIL import Image
import re


ADDON = xbmcaddon.Addon()
ADDON_NAME = ADDON.getAddonInfo('name')
PROFILE_DIR = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
ADDON_DIR = xbmcvfs.translatePath(ADDON.getAddonInfo('path'))
HANDLE = int(sys.argv[1])
BASE_URL = sys.argv[0]
handle = int(sys.argv[1])
ALPHA = 0.85
ZONE_SUMMER = timezone(timedelta(hours=2))
ZONE_WINTER = timezone(timedelta(hours=1))
TEMP_DATE_TIME = re.compile(r"\(\d{1,2}\.\d{1,2}\.\d{4}\s+\d{1,2}:\d{2}\)$")



PROVIDERS = {
    "cro": CroProvider(),
    "stvr": StvrProvider(),
}

def LANG(id):
    return ADDON.getLocalizedString(id)

def notify(text, icon = None, backgr = False):
    if backgr and ADDON.getSetting('notif') not in (True, 'true'):
        return
    icon = icon  if icon is not None else ADDON.getAddonInfo('icon')
    xbmcgui.Dialog().notification(ADDON_NAME, text, icon, 4500)

def _get_dimmed_fanart():
    # The name of the target file with the current ALPHA parameter (eg fanart_dim_85.jpg)
    target_filename = f"fanart_dim_{str(ALPHA).replace('0.','')}.jpg"
    target_path = os.path.join(PROFILE_DIR, target_filename)
    # 1. If the current version already exists, we will immediately return it
    if os.path.exists(target_path):
        return target_path
    # 2. Otherwise, we will delete any older versions with different parameters
    for fname in os.listdir(PROFILE_DIR):
        if fname.startswith("fanart_dim_") and fname.endswith(".jpg"):
            try:
                os.remove(os.path.join(PROFILE_DIR, fname))
            except OSError:
                pass
    # 3. We will generate a new version from the default fanart.jpg in the resources plugin
    source_path = ADDON.getAddonInfo("fanart")
    try:
        img = Image.open(source_path).convert("RGB")
        black = Image.new("RGB", img.size, (0, 0, 0))
        newimg = Image.blend(img, black, alpha=ALPHA)
        newimg.save(target_path, quality=85)
        return target_path
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] Fanart dim error: {e}", xbmc.LOGERROR)
        return source_path

def _get_provider_icon(provider: str) -> str:
    target_filename = f"{provider}_256x256.png"
    return os.path.join(ADDON_DIR, 'resources', target_filename)

def _get_highlight_color() -> str:
    val = (xbmcaddon.Addon().getSetting("highlight_color") or "").strip()
    return val if len(val) == 8 else "FF00FFF0"

def _get_nav_color() -> str:
    val = (xbmcaddon.Addon().getSetting("nav_color") or "").strip()
    return val if len(val) == 8 else "FFFFD700"

def _get_items_per_page() -> int:
    try:
        raw = xbmcaddon.Addon().getSetting("items_per_page")
        val = int(float(raw)) if raw else 50
        return max(10, min(200, val))
    except Exception:
        return 50

def build_url(params: dict) -> str:
    return f"{BASE_URL}?{urlencode(params)}"

def add_dir(label: str, params: dict, icon: str = "", plot: str = "", context_items: list = None):
    li = xbmcgui.ListItem(label=label)
    icon_path = icon or ADDON.getAddonInfo("icon")
    li.setArt({
        "thumb": icon_path,
        "icon": icon_path,
        "poster": icon_path,
        "fanart": _get_dimmed_fanart(),
    })
    info = li.getMusicInfoTag()
    info.setTitle(label)
    if plot:
        info.setComment(plot)
        vinfo = li.getVideoInfoTag()
        vinfo.setTitle(label)
        vinfo.setPlot(plot)
    if context_items:
        li.addContextMenuItems(context_items)
    xbmcplugin.addDirectoryItem(
        handle=HANDLE,
        url=build_url(params),
        listitem=li,
        isFolder=True,
    )

def add_action(label: str, params: dict, icon: str = "", plot: str = ""):
    li = xbmcgui.ListItem(label=label)
    icon_path = icon or ADDON.getAddonInfo("icon")
    li.setArt({
        "thumb": icon_path,
        "icon": icon_path,
        "poster": icon_path,
        "fanart": _get_dimmed_fanart(),
    })
    info = li.getMusicInfoTag()
    info.setTitle(label)
    if plot:
        info.setComment(plot)
    xbmcplugin.addDirectoryItem(
        handle=HANDLE,
        url=build_url(params),
        listitem=li,
        isFolder=False,
    )

def _ends_with_date_and_time(name: str) -> bool:
    return bool(TEMP_DATE_TIME.search(name))

@lru_cache(maxsize=None)
def _dst_range(year: int):
    march = datetime(year, 3, 31, 1, 0, tzinfo=timezone.utc)
    start = march - timedelta(days=(march.weekday() + 1) % 7)
    october = datetime(year, 10, 31, 1, 0, tzinfo=timezone.utc)
    _end = october - timedelta(days=(october.weekday() + 1) % 7)
    return start, _end

def _utc_to_prague(utc_string: str) -> str:
    if not utc_string.endswith("Z"):
        return utc_string
    dt_utc = datetime.fromisoformat(utc_string[:-1] + "+00:00")
    start, _end = _dst_range(dt_utc.year)
    zona = ZONE_SUMMER if start <= dt_utc < _end else ZONE_WINTER
    return dt_utc.astimezone(zona).isoformat(timespec="seconds")


def _format_pub_date(iso_str: str) -> str:
    if not iso_str:
        return ""
    iso_str = _utc_to_prague(iso_str)
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%d.%m.%Y %H:%M")
    except Exception:
        return iso_str[:10]

def _iso_sort_key(iso_str: str) -> int:
    if not iso_str:
        return 0
    try:
        return int(datetime.fromisoformat(iso_str).timestamp())
    except Exception:
        return 0

def _build_show_context_menu(sh, fav_ids: set, sort_map: dict) -> list:
    addon_name = ADDON.getAddonInfo("name")
    items = []
    if sh.id in fav_ids:
        rem_url = build_url({"action": "fav_remove", "show_id": sh.id})
        items.append((LANG(30175).format(addon_name), f"RunPlugin({rem_url})"))
    else:
        add_url = build_url({
            "action": "fav_add",
            "show_id": sh.id,
            "provider": sh.provider,
            "title": sh.title,
            "description": sh.description[:500],
            "image": sh.image,
            "station_name": sh.station_name,
        })
        items.append((LANG(30176).format(addon_name), f"RunPlugin({add_url})"))

    curr_sort = sort_map.get(sh.id, "desc")
    if curr_sort == "asc":
        sort_url = build_url({"action": "set_show_sort", "show_id": sh.id, "sort": "desc"})
        items.append((LANG(30177).format(addon_name), f"RunPlugin({sort_url})"))
    else:
        sort_url = build_url({"action": "set_show_sort", "show_id": sh.id, "sort": "asc"})
        items.append((LANG(30178).format(addon_name), f"RunPlugin({sort_url})"))
    return items

def show_root():
    add_dir(LANG(30150), {"action": "live_groups"}, 'DefaultAddonPVRClient.png', plot=LANG(30151))
    add_dir(LANG(30152), {"action": "favorites_latest"}, 'DefaultRecentlyAddedEpisodes.png', plot=LANG(30153))
    add_dir(LANG(30154), {"action": "favorites_list"}, 'DefaultFavourites.png', plot=LANG(30155))
    add_dir(LANG(30156), {"action": "shows_root"}, 'DefaultAddonMusic.png', plot=LANG(30157))
    add_dir(LANG(30158), {"action": "categories_root"}, 'DefaultGenre.png', plot=LANG(30159))
    add_dir(LANG(30160), {"action": "search_menu"}, 'DefaultMusicSearch.png', plot=LANG(30161))
    add_dir(LANG(30162), {"action": "settings"}, 'DefaultAddonProgram.png', plot=LANG(30163))
    xbmcplugin.endOfDirectory(HANDLE)

def show_live_groups():
    nav_color = _get_nav_color()
    add_dir(LANG(30164), {"action": "live_list", "provider": "cro", "group": "allover"}, _get_provider_icon("cro"))
    add_dir(LANG(30165), {"action": "live_list", "provider": "cro", "group": "regional"}, _get_provider_icon("cro"))
    add_dir(LANG(30166), {"action": "live_list", "provider": "stvr", "group": "stvr"}, _get_provider_icon("stvr"))
    add_action(
        LANG(30167).format(nav_color),
        {"action": "select_stations"},
        'DefaultAddonProgram.png',
        plot=LANG(30168),
    )
    xbmcplugin.endOfDirectory(HANDLE)

def show_live_list(provider_id: str, group: str):
    provider = PROVIDERS.get(provider_id)
    if not provider:
        xbmcplugin.endOfDirectory(HANDLE)
        return

    stations = filter_visible_stations([s for s in provider.get_stations() if s.group == group])
    now_playing = provider.get_now_playing()
    hl_color = _get_highlight_color()
    hidden = get_hidden_station_ids()
    noadhoc = "adhoc" in hidden
    min_end_ts = 0

    for st in stations:
        prog = now_playing.get(st.id)
        if noadhoc and st.ad_hoc:
            continue
        if prog:
            t_start = datetime.fromtimestamp(prog.start_ts).strftime("%H:%M") if prog.start_ts else ""
            t_end = datetime.fromtimestamp(prog.end_ts).strftime("%H:%M") if prog.end_ts else ""
            time_str = f" ({t_start}–{t_end})" if (t_start and t_end) else ""
            label = f"{st.name} » [COLOR={hl_color}]{prog.title}[/COLOR] «{time_str}"
            display_title = prog.title
            plot_parts = [p for p in (prog.description, prog.next_info) if p]
            plot = "\n".join(plot_parts)
            if prog.end_ts > 0 and (min_end_ts == 0 or prog.end_ts < min_end_ts):
                min_end_ts = prog.end_ts
        else:
            label = st.name
            display_title = st.name
            plot = ""

        li = xbmcgui.ListItem(label = label, path = st.stream_url, offscreen = True)
        li.setProperty("IsPlayable", "false")
        station_logo = st.logo or ADDON.getAddonInfo("icon")
        prog_thumb = (prog.image if (prog and prog.image) else station_logo)
        li.setArt({
            "icon": station_logo,
            "thumb": prog_thumb,
            "poster": prog_thumb,
            "fanart": _get_dimmed_fanart(),
        })

        # ATTENTION ! You cannot use MusicInfoTag and VideoInfoTag simultaneously in this menu! 
        #             Doing so would result in a duplicated context menu!        
        #             But without VideoInfoTag, you can't set the "plot".
        if plot:
            vinfo = li.getVideoInfoTag()
            vinfo.setPlot(plot)
            #vinfo.setTitle(display_title)

        if not st.ad_hoc:
            hide_url = build_url({"action": "hide_station", "station_id": st.id})
            li.addContextMenuItems([(LANG(30170), f"RunPlugin({hide_url})"),])
        else:
            hide_url = build_url({"action": "hide_adhoc"})
            li.addContextMenuItems([(LANG(30184), f"RunPlugin({hide_url})"),])

        json_data=json.dumps({
            "provider": st.provider,
            "station_id": st.id,
            "play_url":st.stream_url.replace("https", "http"),
            "name": st.name,
            "logo": st.logo,
            "use_icy": st.use_icy,
            "title": prog.title if prog else st.name,
            "desc": prog.description if prog else "",
            "next_info": prog.next_info if prog else "",
            "image": prog.image if prog else "",
            "start_ts": prog.start_ts if prog else "",
            "end_ts": prog.end_ts if prog else "",
        })

        url = build_url({
            "action": "play_live",
            "json_data": json_data,
        })
        xbmcplugin.addDirectoryItem(handle=HANDLE, url=url, listitem=li, isFolder=False)

    win = xbmcgui.Window(10000)
    win.setProperty("czsk_radio.next_refresh_ts", str(min_end_ts))
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc = False)

def play_live(json_data: str):
    data=json.loads(json_data)
    play_url = data.get('play_url')
    hl_color = _get_highlight_color()

    title = data.get('title') if not data.get('use_icy') else data.get('name')
    plot_parts = [p for p in (data.get('desc'), data.get('next_info')) if p]
    plot = "\n".join(plot_parts)
    art_thumb = (data.get('image') if data.get('image') else data.get('logo')) or ADDON.getAddonInfo("icon")
    t_start = datetime.fromtimestamp(data.get('start_ts')).strftime("%H:%M") if data.get('start_ts') else ""
    t_end = datetime.fromtimestamp(data.get('end_ts')).strftime("%H:%M") if data.get('end_ts') else ""
    time_str = f" ({t_start}–{t_end})" if (t_start and t_end) else ""
    label = data.get('name') if not time_str else f"{data.get('name')} » [COLOR={hl_color}]{data.get('title')}[/COLOR] «{time_str}"

    li = xbmcgui.ListItem(path = play_url)
    li.setLabel(label)
    li.setMimeType("audio/aac" if play_url.endswith('aac') else "audio/mpeg")
    li.setContentLookup(False)
    li.setIsFolder(False)

    li.setArt({
        "thumb": art_thumb,
        "icon": data.get('logo') or ADDON.getAddonInfo("icon"),
        "fanart": _get_dimmed_fanart(),
    })
    info = li.getMusicInfoTag()
    info.setTitle(label)
    info.setArtist(plot)
    info.setAlbum(LANG(30169))
    info.setComment(data.get('desc'))
    if plot:
        info.setComment(plot)

    win = xbmcgui.Window(10000)

    win.setProperty("czsk_radio.active_station", json.dumps({
        "id": data.get('station_id'),
        "provider": data.get('provider'),
        "name": data.get('name'),
        "stream_url": play_url,
        "logo": data.get('logo'),
        "use_icy": data.get('use_icy'),
    }))
    settings = ADDON.getSettings()
    xbmc.Player().play(play_url, li, windowed = not settings.getBool('open_player_live'))
    del li

# ------------------------------------------------------------------
# FAVORITE SHOWS AND LATEST EPISODES OF FAVORITE
# ------------------------------------------------------------------
def show_favorites_list():
    fav_shows = favorites_db.list_favorites()
    fav_shows.sort(key=lambda s: czech_sort.key(s.title))

    if not fav_shows:
        notify(LANG(30200))
        xbmcplugin.endOfDirectory(HANDLE)
        return

    fav_ids = {sh.id for sh in fav_shows}
    sort_map = favorites_db.get_all_show_sorts()

    for sh in fav_shows:
        prov_tag = "ČRo" if sh.provider == "cro" else "STVR"
        st_part = f" ({sh.station_name})" if sh.station_name else ""
        label = f"[{prov_tag}] {sh.title}{st_part}"
        ctx = _build_show_context_menu(sh, fav_ids, sort_map)
        add_dir(
            label,
            {
                "action": "episodes_list",
                "provider": sh.provider,
                "show_id": sh.id,
                "show_title": sh.title,
                "show_image": sh.image,
                "page": 1,
            },
            icon=sh.image,
            plot=sh.description,
            context_items=ctx,
        )

    xbmcplugin.endOfDirectory(HANDLE)

def show_favorites_latest():
    sort_map = favorites_db.get_all_show_sorts()
    fav_shows = [sh for sh in favorites_db.list_favorites()]
    if not fav_shows:
        notify(LANG(30201), xbmcgui.NOTIFICATION_INFO)
        xbmcplugin.endOfDirectory(HANDLE)
        return

    def _fetch_latest_for_show(sh):
        prov = PROVIDERS.get(sh.provider)
        if not prov:
            return []
        # With STVR, multi-part reads have a reversed timestamp for individual parts, we take the first 5 from the API
        try:
            if (sort_map.get(sh.id, "desc") == "desc"):
                eps, _ = prov.get_episodes(show_id=sh.id, sort="desc", page=1, limit=5)
                return eps[:5]

            else:
                eps, _ = prov.get_episodes(show_id=sh.id, sort="desc", page=-1, limit=5)
                return eps[-5:]
        except Exception:
            return []

    all_episodes = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for eps in pool.map(_fetch_latest_for_show, fav_shows):
            all_episodes.extend(eps)

    all_episodes.sort(key=lambda e: _iso_sort_key(e.published_at), reverse=True)
    limit = _get_items_per_page()
    all_episodes = all_episodes[:limit]

    show_map = {sh.id: sh for sh in fav_shows}

    for ep in all_episodes:
        sh = show_map.get(ep.show_id)
        prov_tag = "ČRo" if ep.provider == "cro" else "STVR"
        date_str = _format_pub_date(ep.published_at)
        date_part = f" ({date_str})" if date_str else ""
        effective_show = ep.show_title or (sh.title if sh else "")
        title_text = (
            f"{effective_show}: {ep.title}"
            if effective_show and effective_show.lower() not in ep.title.lower()
            else ep.title
        )
        label = f"[{prov_tag}] {title_text}"
        if not _ends_with_date_and_time(label):
            if ep.part:
                label += f" ({ep.part}/{ep.total_parts})"
            if date_str:
                label += f" ({date_str})"
        ep_thumb = ep.image or (sh.image if sh else "") or ADDON.getAddonInfo("icon")

        li = xbmcgui.ListItem(label=label)
        li.setProperty("IsPlayable", "true")
        li.setArt({
            "icon": ep_thumb,
            "thumb": ep_thumb,
            "poster": ep_thumb,
            "fanart": _get_dimmed_fanart(),
        })

        vinfo = li.getVideoInfoTag()
        if ep.description:
            vinfo.setPlot(ep.description)
        if ep.duration > 0:
            vinfo.setDuration(ep.duration)

        play_url = build_url({
            "action": "play_episode",
            "audio_url": ep.audio_url,
            "title": ep.title,
            "show_title": effective_show,
            "image": ep_thumb,
            "description": ep.description[:500],
            "duration": ep.duration,
        })
        xbmcplugin.addDirectoryItem(handle=HANDLE, url=play_url, listitem=li, isFolder=False)

    xbmcplugin.endOfDirectory(HANDLE)

# ------------------------------------------------------------------
# ARCHIVE: Shows and Podcasts + Topics and Categories
# ------------------------------------------------------------------
def show_archive_providers(target_action: str):
    add_dir(
        LANG(30171),
        {"action": target_action, "provider": "cro"},
         _get_provider_icon("cro"),
        plot=LANG(30172),
    )
    add_dir(
        LANG(30173),
        {"action": target_action, "provider": "stvr"},
         _get_provider_icon("stvr"),
        plot=LANG(30174),
    )
    xbmcplugin.endOfDirectory(HANDLE)

def show_archive_stations(provider_id: str):
    provider = PROVIDERS.get(provider_id)
    if not provider:
        xbmcplugin.endOfDirectory(HANDLE)
        return

    add_dir(
        LANG(30100),
        {"action": "shows_list", "provider": provider_id, "page": 1},
        'DefaultAddonMusic.png',
        plot=LANG(30101),
    )
    add_dir(
        LANG(30102),
        {"action": "shows_alphabet", "provider": provider_id},
        'DefaultMusicVideoTitle.png',
        plot=LANG(30103),
    )

    for st in provider.get_stations():
        add_dir(
            st.name,
            {"action": "shows_list", "provider": provider_id, "station_id": st.id, "page": 1},
            icon=st.logo,
            plot=LANG(30104).format(st.name),
        )

    xbmcplugin.endOfDirectory(HANDLE)

def show_categories_list(provider_id: str):
    provider = PROVIDERS.get(provider_id)
    if not provider:
        xbmcplugin.endOfDirectory(HANDLE)
        return

    categories = provider.get_categories()
    for cat in categories:
        if cat.id.startswith(("cro:top:", "cro:cat:")):
            params = {
                "action": "episodes_list",
                "provider": provider_id,
                "show_id": cat.id,
                "show_title": cat.name,
                "show_image": cat.image,
                "category_id": cat.id,
                "sort": "desc",
                "page": 1,
            }
        else:
            params = {
                "action": "shows_list",
                "provider": provider_id,
                "category_id": cat.id,
                "page": 1,
            }
        add_dir(
            cat.name,
            params,
            icon=cat.image,
        )

    xbmcplugin.endOfDirectory(HANDLE)

def show_shows_list(
    provider_id: str,
    station_id: str = "",
    category_id: str = "",
    page: int = 1,
):
    provider = PROVIDERS.get(provider_id)
    if not provider:
        xbmcplugin.endOfDirectory(HANDLE)
        return

    nav_color = _get_nav_color()
    limit = _get_items_per_page()

    if page > 1:
        target_params = (
            {"action": "categories_list", "provider": provider_id}
            if category_id
            else {"action": "shows_stations", "provider": provider_id}
        )
        add_action(
            LANG(30105).format(nav_color),
            {"action": "nav_back", "target": urlencode(target_params)},
            'DefaultFolderBack.png'
        )

    shows, has_more = provider.get_shows(
        station_id=station_id or None,
        category_id=category_id or None,
        page=page,
        limit=limit,
    )

    fav_ids = favorites_db.get_favorite_ids()
    sort_map = favorites_db.get_all_show_sorts()

    for sh in shows:
        star = "★ " if sh.id in fav_ids else ""
        label = f"{star}{sh.title} ({sh.station_name})" if sh.station_name else f"{star}{sh.title}"
        ep_params = {
            "action": "episodes_list",
            "provider": provider_id,
            "show_id": sh.id,
            "show_title": sh.title,
            "show_image": sh.image,
            "page": 1,
        }
        if station_id:
            ep_params["station_id"] = station_id
        if category_id:
            ep_params["category_id"] = category_id

        ctx = _build_show_context_menu(sh, fav_ids, sort_map)
        add_dir(
            label,
            ep_params,
            icon=sh.image,
            plot=sh.description,
            context_items=ctx,
        )

    if has_more:
        next_params = {
            "action": "shows_list",
            "provider": provider_id,
            "page": page + 1,
        }
        if station_id:
            next_params["station_id"] = station_id
        if category_id:
            next_params["category_id"] = category_id
        add_dir(LANG(30106).format(nav_color, page + 1), next_params, 'DefaultFolder.png')

    xbmcplugin.endOfDirectory(HANDLE)

def show_episodes_list(
    provider_id: str,
    show_id: str,
    show_title: str = "",
    show_image: str = "",
    station_id: str = "",
    category_id: str = "",
    sort: str = "",
    page: int = 1,
):
    provider = PROVIDERS.get(provider_id)
    if not provider:
        xbmcplugin.endOfDirectory(HANDLE)
        return

    nav_color = _get_nav_color()
    limit = _get_items_per_page()

    # If the sort was not passed in the URL, we retrieve the saved show preference from the database
    if sort in ("asc", "desc"):
        effective_sort = sort
    else:
        effective_sort = favorites_db.get_show_sort(show_id, default="desc")

    if page > 1:
        if show_id.startswith(("cro:top:", "cro:cat:")):
            back_label = LANG(30107)
            target_params = {"action": "categories_list", "provider": provider_id}
        else:
            back_label = LANG(30108)
            target_params = {"action": "shows_list", "provider": provider_id, "page": 1}
            if station_id:
                target_params["station_id"] = station_id
            if category_id:
                target_params["category_id"] = category_id

        add_action(
            f"[COLOR={nav_color}]{back_label}[/COLOR]",
            {"action": "nav_back", "target": urlencode(target_params)},
            icon='DefaultFolderBack.png'
        )

    if provider_id == "stvr":
        toggle_label = (
            LANG(30109).format(nav_color)
            if effective_sort == "asc"
            else LANG(30110).format(nav_color)
        )
    else:
        toggle_label = (
            LANG(30111).format(nav_color)
            if effective_sort == "asc"
            else LANG(30112).format(nav_color)
        )
    next_sort = "desc" if effective_sort == "asc" else "asc"

    toggle_params = {
        "action": "episodes_list",
        "provider": provider_id,
        "show_id": show_id,
        "show_title": show_title,
        "show_image": show_image,
        "sort": next_sort,
        "save_sort": "1",
        "page": 1,
    }
    if station_id:
        toggle_params["station_id"] = station_id
    if category_id:
        toggle_params["category_id"] = category_id

    add_dir(
        toggle_label,
        toggle_params,
        icon = 'DefaultAddonsUpdates.png',
        plot=LANG(30113),
    )

    episodes, has_more = provider.get_episodes(
        show_id=show_id,
        sort=effective_sort,
        page=page,
        limit=limit,
    )

    for idx, ep in enumerate(episodes):
        date_str = _format_pub_date(ep.published_at)
        label = ep.title
        if not _ends_with_date_and_time(label):
            if ep.part:
                label += f" ({ep.part}/{ep.total_parts})"
            if date_str:
                label += f" ({date_str})"
        ep_thumb = ep.image or show_image or ADDON.getAddonInfo("icon")
        effective_show = ep.show_title or show_title

        li = xbmcgui.ListItem(label=label)
        li.setProperty("IsPlayable", "true")
        li.setArt({
            "icon": ep_thumb,
            "thumb": ep_thumb,
            "poster": ep_thumb,
            "fanart": _get_dimmed_fanart(),
        })

        vinfo = li.getVideoInfoTag()
        if ep.description:
            vinfo.setPlot(ep.description)
        if ep.duration > 0:
            vinfo.setDuration(ep.duration)

        play_dict = {
            "action": "play_episode",
            "audio_url": ep.audio_url,
            "title": label,
            "show_title": effective_show,
            "image": ep_thumb,
            "description": ep.description[:500],
            "duration": ep.duration,
        }
        if has_more and idx == len(episodes) - 1:
            play_dict["next_page_ctx"] = json.dumps({
                "trigger_url": ep.audio_url,
                "provider": provider_id,
                "show_id": show_id,
                "show_title": show_title,
                "show_image": show_image,
                "sort": effective_sort,
                "page": page + 1,
                "limit": limit,
            })

        play_url = build_url(play_dict)
        xbmcplugin.addDirectoryItem(handle=HANDLE, url=play_url, listitem=li, isFolder=False)

    if has_more:
        next_ep_params = {
            "action": "episodes_list",
            "provider": provider_id,
            "show_id": show_id,
            "show_title": show_title,
            "show_image": show_image,
            "sort": effective_sort,
            "page": page + 1,
        }
        if station_id:
            next_ep_params["station_id"] = station_id
        if category_id:
            next_ep_params["category_id"] = category_id

        add_dir(
            LANG(30114).format(nav_color, page + 1),
            next_ep_params,
            icon='DefaultFolder.png',
        )
    xbmcplugin.endOfDirectory(HANDLE)

def play_episode(params: dict):
    audio_url = params.get("audio_url", "")
    if not audio_url:
        return

    title = params.get("title", "")
    show_title = params.get("show_title", "")
    image = params.get("image") or ADDON.getAddonInfo("icon")
    description = params.get("description", "")
    duration = int(params.get("duration") or 0)

    li = xbmcgui.ListItem(path=audio_url)
    li.setProperty("IsPlayable", "true")
    li.setArt({
        "thumb": image,
        "icon": image,
        "poster": image,
        "fanart": _get_dimmed_fanart(),
    })

    info = li.getMusicInfoTag()
    info.setTitle(title)
    if show_title:
        info.setAlbum(description)
        info.setArtist(show_title)
    if duration > 0:
        info.setDuration(duration)
    if description:
        info.setComment(description)

    win = xbmcgui.Window(10000)
    win.setProperty("czsk_radio.active_station", json.dumps({
        "id": "archive",
        "provider": "archive",
        "name": show_title or title,
        "stream_url": audio_url,
        "logo": image,
        "use_icy": False,
    }))
    next_page_ctx = params.get("next_page_ctx", "")
    if next_page_ctx:
        win.setProperty("czsk_radio.next_page_ctx", next_page_ctx)

    xbmcplugin.setResolvedUrl(HANDLE, True, li)
    
    settings = ADDON.getSettings()
    if settings.getBool('open_player_archive'):
        player = xbmc.Player()
        monitor = xbmc.Monitor()
        # Wait max. 10 sec.
        for _ in range(50):
            if monitor.abortRequested():
                break
            if player.isPlaying():
                xbmc.sleep(100)
                xbmc.executeJSONRPC(json.dumps({
                    "jsonrpc": "2.0",
                    "method": "GUI.SetFullscreen",
                    "params": {"fullscreen": True},
                    "id": 1
                }))
            xbmc.sleep(200)

# ------------------------------------------------------------------
# SEARCH ACROSS ČRo AND STVR + HISTORY
# ------------------------------------------------------------------
def _get_search_history_path() -> str:
    if not os.path.exists(PROFILE_DIR):
        os.makedirs(PROFILE_DIR, exist_ok=True)
    return os.path.join(PROFILE_DIR, "search_history.json")

def _load_search_history() -> list:
    path = _get_search_history_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [str(x) for x in data if isinstance(x, str) and x.strip()]
    except Exception:
        return []

def _save_search_query(query: str):
    q = query.strip()
    if not q:
        return
    history = [x for x in _load_search_history() if x.lower() != q.lower()]
    history.insert(0, q)
    history = history[:15]
    try:
        with open(_get_search_history_path(), "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except Exception as e:
        xbmc.log("[ČRo & STVR] Chyba uložení historie hledání: {}".format(e), xbmc.LOGWARNING)

def _remove_search_query(query: str):
    q = query.strip().lower()
    if not q:
        return
    history = [x for x in _load_search_history() if x.lower() != q]
    try:
        with open(_get_search_history_path(), "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except Exception as e:
        xbmc.log("[ČRo & STVR] Chyba odstranění položky historie: {}".format(e), xbmc.LOGWARNING)

def _clear_search_history():
    path = _get_search_history_path()
    try:
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass

def show_search_menu():
    nav_color = _get_nav_color()
    add_dir(
        LANG(30115).format(nav_color),
        {"action": "search"},
        'DefaultMusicSearch.png',
        plot=LANG(30116),
    )

    history = _load_search_history()
    icon_path = ADDON.getAddonInfo("icon")
    fanart_path =  _get_dimmed_fanart()


    for term in history:
        li = xbmcgui.ListItem(label=term)
        li.setArt({
            "thumb": icon_path,
            "icon": icon_path,
            "poster": icon_path,
            "fanart": fanart_path,
        })
        info = li.getMusicInfoTag()
        info.setTitle(term)
        info.setComment(LANG(30117).format(term))

        remove_url = build_url({"action": "search_remove", "q": term})
        li.addContextMenuItems([
            (LANG(30118), f"RunPlugin({remove_url})"),
        ])

        xbmcplugin.addDirectoryItem(
            handle=HANDLE,
            url=build_url({"action": "search", "q": term}),
            listitem=li,
            isFolder=True,
        )

    if history:
        add_action(
            LANG(30119).format(nav_color),
            {"action": "search_clear"},
            'DefaultAddonNone.png',
            plot=LANG(30120),
        )

    xbmcplugin.endOfDirectory(HANDLE)

def show_search_results(query: str = ""):
    q = (query or "").strip()
    if not q:
        q = (xbmcgui.Dialog().input(LANG(30121)) or "").strip()
        if not q:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
            return
        if len(q) < 3:
            notify(LANG(30202), xbmcgui.NOTIFICATION_INFO)
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
            return

    _save_search_query(q)

    hl_color = _get_highlight_color()
    limit = max(10, _get_items_per_page() // 2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_cro = pool.submit(PROVIDERS["cro"].search, q, limit)
        fut_stvr = pool.submit(PROVIDERS["stvr"].search, q, limit)
        cro_shows, cro_eps = fut_cro.result()
        stvr_shows, stvr_eps = fut_stvr.result()

    if not any((cro_shows, stvr_shows, cro_eps, stvr_eps)):
        notify(LANG(30203).format(q), xbmcgui.NOTIFICATION_INFO)

    fav_ids = favorites_db.get_favorite_ids()
    sort_map = favorites_db.get_all_show_sorts()

    # 1. Found shows and podcasts (folders)
    for tag, shows in ((LANG(30122), cro_shows), (LANG(30123), stvr_shows)):
        for sh in shows:
            star = "★ " if sh.id in fav_ids else ""
            st_part = f" – {sh.station_name}" if sh.station_name else ""
            label = "[COLOR={}][{}][/COLOR] {}{}{}".format(hl_color, tag, star, sh.title, st_part)
            ctx = _build_show_context_menu(sh, fav_ids, sort_map)
            add_dir(
                label,
                {
                    "action": "episodes_list",
                    "provider": sh.provider,
                    "show_id": sh.id,
                    "show_title": sh.title,
                    "show_image": sh.image,
                    "page": 1,
                },
                icon=sh.image,
                plot=sh.description,
                context_items=ctx,
            )

    # 2. Found episodes (playable)
    for tag, episodes in (("ČRo", cro_eps), ("STVR", stvr_eps)):
        for ep in episodes:
            date_str = _format_pub_date(ep.published_at)
            date_part = f" ({date_str})" if date_str else ""
            label = f"[{tag}] {ep.title}"
            if not _ends_with_date_and_time(label):
                if ep.part:
                    label += f" ({ep.part}/{ep.total_parts})"
                if date_part:
                    label += f" ({date_str})"
            ep_thumb = ep.image or ADDON.getAddonInfo("icon")

            li = xbmcgui.ListItem(label=label)
            li.setProperty("IsPlayable", "true")
            li.setArt({
                "icon": ep_thumb,
                "thumb": ep_thumb,
                "poster": ep_thumb,
                "fanart": _get_dimmed_fanart(),
            })

            vinfo = li.getVideoInfoTag()
            if ep.description:
                vinfo.setPlot(ep.description)
            if ep.duration > 0:
                vinfo.setDuration(ep.duration)

            play_url = build_url({
                "action": "play_episode",
                "audio_url": ep.audio_url,
                "title": ep.title,
                "show_title": ep.show_title,
                "image": ep_thumb,
                "description": ep.description[:500],
                "duration": ep.duration,
            })
            xbmcplugin.addDirectoryItem(handle=HANDLE, url=play_url, listitem=li, isFolder=False)

    xbmcplugin.endOfDirectory(HANDLE)


ALPHABET_CRO = [
    "0-9", "A", "B", "C", "Č", "D", "Ď", "E", "F", "G", "H", "Ch",
    "I", "J", "K", "L", "M", "N", "O", "P", "Q", "R", "Ř", "S", "Š",
    "T", "Ť", "U", "V", "W", "X", "Y", "Z", "Ž",
]

ALPHABET_STVR = [
    "0-9", "A", "B", "C", "Č", "D", "Ď", "E", "F", "G", "H", "Ch",
    "I", "J", "K", "L", "Ľ", "M", "N", "Ň", "O", "P", "Q", "R",
    "S", "Š", "T", "Ť", "U", "V", "W", "X", "Y", "Z", "Ž",
]

def show_alphabet_menu(provider_id: str):
    letters = ALPHABET_STVR if provider_id == "stvr" else ALPHABET_CRO
    for letter in letters:
        add_dir(
            letter,
            {"action": "shows_letter", "provider": provider_id, "letter": letter},
             plot=LANG(30124).format(letter),
        )
    xbmcplugin.endOfDirectory(HANDLE)

def show_shows_by_letter(provider_id: str, letter: str):
    provider = PROVIDERS.get(provider_id)
    if not provider:
        xbmcplugin.endOfDirectory(HANDLE)
        return

    shows = provider.get_shows_by_letter(letter)
    fav_ids = favorites_db.get_favorite_ids()
    sort_map = favorites_db.get_all_show_sorts()

    for sh in shows:
        star = "★ " if sh.id in fav_ids else ""
        label = f"{star}{sh.title} ({sh.station_name})" if sh.station_name else f"{star}{sh.title}"
        ctx = _build_show_context_menu(sh, fav_ids, sort_map)
        add_dir(
            label,
            {
                "action": "episodes_list",
                "provider": provider_id,
                "show_id": sh.id,
                "show_title": sh.title,
                "show_image": sh.image,
                "page": 1,
            },
            icon=sh.image,
            plot=sh.description,
            context_items=ctx,
        )

    xbmcplugin.endOfDirectory(HANDLE)

def router():
    addon_name = ADDON.getAddonInfo("name")
    params = dict(parse_qsl(sys.argv[2][1:]))
    action = params.get("action")
    method = params.get("method")

    if method and method in ("playlist", "epg"):
        message = "ERROR 0"
        try:
            cro = CroProvider()
            stvr = StvrProvider()
            stations = cro.get_stations() + stvr.get_stations()
            output_file = params.get("output")
            if method == "playlist":
                message = pvr_gen.write_playlist(stations, output_path=output_file)
            elif method == "epg":
                message = pvr_gen.write_epg(stations, cro, stvr, output_path=output_file)
        except Exception as e:
            message = f"ERROR: {e}"
            import traceback
            xbmc.log("[ČRo & STVR] PVR {} FAILED:\n{}".format(method, traceback.format_exc()), xbmc.LOGERROR)

        xbmcplugin.addDirectoryItem(handle, quote(message), xbmcgui.ListItem())
        xbmcplugin.endOfDirectory(handle, succeeded=True)
        return

    if not action:
        show_root()
    elif action == "live_groups":
        show_live_groups()
    elif action == "live_list":
        show_live_list(params.get("provider", ""), params.get("group", ""))
    elif action == "play_live":
        play_live(params.get("json_data"))
    elif action == "select_stations":
        cro_stations = [s for s in PROVIDERS["cro"].get_stations() if not s.ad_hoc]
        stvr_stations = PROVIDERS["stvr"].get_stations()
        all_stations = cro_stations + stvr_stations
        if open_station_selector(all_stations):
            notify(LANG(30204), xbmcgui.NOTIFICATION_INFO)
            xbmc.executebuiltin("Container.Refresh")
    elif action == "hide_station":
        hide_station(params.get("station_id", ""))
        xbmc.executebuiltin("Container.Refresh")
    elif action == "hide_adhoc":
        hide_adhoc()
        xbmc.executebuiltin("Container.Refresh")
    elif action == "favorites_list":
        show_favorites_list()
    elif action == "favorites_latest":
        show_favorites_latest()
    elif action == "fav_add":
        favorites_db.add_favorite(
            show_id=params.get("show_id", ""),
            provider=params.get("provider", ""),
            title=params.get("title", ""),
            description=params.get("description", ""),
            image=params.get("image", ""),
            station_name=params.get("station_name", ""),
        )
        notify(LANG(30205).format(params.get('title', '')), xbmcgui.NOTIFICATION_INFO)
        xbmc.executebuiltin("Container.Refresh")
    elif action == "fav_remove":
        favorites_db.remove_favorite(params.get("show_id", ""))
        notify(LANG(30206), xbmcgui.NOTIFICATION_INFO)
        xbmc.executebuiltin("Container.Refresh")
    elif action == "set_show_sort":
        favorites_db.set_show_sort(params.get("show_id", ""), params.get("sort", "desc"))
        xbmc.executebuiltin("Container.Refresh")
    elif action == "shows_root":
        show_archive_providers("shows_stations")
    elif action == "shows_stations":
        show_archive_stations(params.get("provider", ""))
    elif action == "categories_root":
        show_archive_providers("categories_list")
    elif action == "categories_list":
        show_categories_list(params.get("provider", ""))
    elif action == "shows_list":
        show_shows_list(
            provider_id=params.get("provider", ""),
            station_id=params.get("station_id", ""),
            category_id=params.get("category_id", ""),
            page=int(params.get("page") or 1),
        )
    elif action == "episodes_list":
        if params.get("save_sort") == "1" and params.get("sort") in ("asc", "desc"):
            favorites_db.set_show_sort(params.get("show_id", ""), params.get("sort", "desc"))
        show_episodes_list(
            provider_id=params.get("provider", ""),
            show_id=params.get("show_id", ""),
            show_title=params.get("show_title", ""),
            show_image=params.get("show_image", ""),
            station_id=params.get("station_id", ""),
            category_id=params.get("category_id", ""),
            sort=params.get("sort", ""),
            page=int(params.get("page") or 1),
        )
    elif action == "play_episode":
        play_episode(params)
    elif action == "search_menu":
        show_search_menu()
    elif action == "search_remove":
        _remove_search_query(params.get("q", ""))
        xbmc.executebuiltin("Container.Refresh")
    elif action == "search_clear":
        _clear_search_history()
        xbmc.executebuiltin("Container.Refresh")
    elif action == "search":
        show_search_results(params.get("q", ""))
    elif action == "nav_back":
        target_qs = params.get("target", "")
        target_url = f"{BASE_URL}?{target_qs}" if target_qs else BASE_URL
        xbmc.executebuiltin(f"Container.Update({target_url},replace)")
    elif action == "settings":
        ADDON.openSettings()
    elif action == "shows_alphabet":
        show_alphabet_menu(params.get("provider", ""))
    elif action == "shows_letter":
        show_shows_by_letter(params.get("provider", ""), params.get("letter", ""))
