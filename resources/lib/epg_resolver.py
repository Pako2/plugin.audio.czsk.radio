# -*- coding: utf-8 -*-
# resources/lib/epg_resolver.py
import re
import sys
import json
from urllib.request import urlopen, Request
import xbmc
import xbmcaddon
import xbmcgui
from datetime import datetime, timedelta, date
import html

from resources.lib.providers.cro import CroProvider
from resources.lib.providers.stvr import StvrProvider

ADDON = xbmcaddon.Addon()
ADDON_NAME = ADDON.getAddonInfo('name')
MERIDIEM = xbmc.getRegion('meridiem')

CRO_API_BASE = 'https://' + 'api.mujrozhlas.cz'
STVR_API_BASE = 'https://' + 'api-audio.stvr.sk'


def LANG(id):
    return ADDON.getLocalizedString(id)

def notify(text, icon = None, backgr = False):
    if backgr and ADDON.getSetting('notif') not in (True, 'true'):
        return
    icon = icon if icon is not None else ADDON.getAddonInfo('icon')
    xbmcgui.Dialog().notification(ADDON_NAME, text, icon, 4500)

def _strip_html(text):
    if not text:
        return ''
    no_tags = re.sub(r'<[^>]+>', ' ', text)
    clean = html.unescape(html.unescape(no_tags))
    clean = clean.replace('\xa0', ' ').replace('&nbsp;', ' ')
    return re.sub(r'\s+', ' ', clean).strip()


def _get_json(url):
    try:
        req = Request(url, headers={'User-Agent': 'Kodi-CZSK-Radio/0.0.1'})
        with urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except Exception as e:
        xbmc.log(f'[ČRo & STVR] EPG resolver HTTP error: {e} ({url})', xbmc.LOGERROR)
        return None

def _format_local_dt(iso_str):
    if not iso_str:
        return ''
    try:
        dt = datetime.fromisoformat(iso_str).astimezone()
        return dt.strftime('%Y-%m-%d %H:%M')
    except Exception:
        return iso_str[:16].replace('T', ' ')

def _get_numbers(txt):
    cleaned = ''.join((ch if ch in '0123456789' else ' ') for ch in (txt or ''))
    return [int(i) for i in cleaned.split()]


def parse_kodi_date(short_date, long_date):
    """Converts the date from Kodi ListItem to YYYY-MM-DD regardless of regional setting."""
    ix = short_date.find(' ')
    part = short_date[:ix] if ix != -1 else short_date
    lnums = _get_numbers(long_date)
    snums = _get_numbers(part)
    if not lnums or len(snums) < 2:
        return ''
    year = max(lnums)
    day = min(lnums)
    if day in snums:
        snums.remove(day)
    month = min(snums)
    return f'{year:04d}-{month:02d}-{day:02d}'


def parse_kodi_time(time_str):
    """Converts time from Kodi ListItem to HH:MM independent of 12h/24h format."""
    nums = _get_numbers(time_str)
    if len(nums) < 2:
        return ''
    h, m = nums[0], nums[1]
    if len(MERIDIEM) > 2 and '/' in MERIDIEM:
        am_str, pm_str = MERIDIEM.split('/', 1)
        if time_str.endswith(am_str) and h == 12:
            h = 0
        elif time_str.endswith(pm_str) and h < 12:
            h += 12
    return f'{h:02d}:{m:02d}'


def _select_cro_audiolink(audio_links, for_play=True):
    """It will select the best audio link (prefers mp3/aac download, hls backup ondemand)."""
    if not audio_links:
        return None
    if for_play:
        downloads = [a for a in audio_links if a.get('linkType') == 'download']
        mp3s = [a for a in downloads if a.get('variant') == 'mp3']
        if mp3s:
            return mp3s[0]
        if downloads:
            return downloads[0]
        hls = [a for a in audio_links if a.get('linkType') == 'ondemand' and a.get('variant') == 'hls']
        if hls:
            return hls[0]
        ondemand = [a for a in audio_links if a.get('linkType') == 'ondemand']
        if ondemand:
            return ondemand[0]
    else:
        hls = [a for a in audio_links if a.get('linkType') == 'ondemand' and a.get('variant') == 'hls']
        if hls:
            return hls[0]
        downloads = [a for a in audio_links if a.get('linkType') == 'download']
        if downloads:
            return downloads[0]
    return None


def _find_cro_station_uuid(channel_name):
    """Finds the UUID of the CRo station by shortTitle (ChannelName in EPG)."""
    url = CRO_API_BASE + '/stations?page[limit]=100'
    data = _get_json(url)
    if not data or 'data' not in data:
        return None
    for st in data['data']:
        attrs = st.get('attributes') or {}
        if attrs.get('shortTitle') == channel_name:
            return st.get('id')
    return None


def _find_cro_show_id_by_title(stat_uuid, titles):
    """Backup lookup of the UUID of the program by name on the given station."""
    clean_titles = [t.strip() for t in titles if t and t.strip()]
    if not clean_titles:
        return None

    limit = 50
    offset = 0
    while True:
        url = CRO_API_BASE + f'/stations/{stat_uuid}/shows?page[limit]={limit}&page[offset]={offset}'
        data = _get_json(url)
        if not data or 'data' not in data:
            break
        items = data['data']
        if not items:
            break
        for itm in items:
            s_title = (itm.get('attributes') or {}).get('title') or ''
            if s_title in clean_titles:
                return itm.get('id')
        total = (data.get('meta') or {}).get('count', 0)
        offset += limit
        if offset >= total:
            break
    return None


def _find_cro_episodes_for_date(show_id, day_str, since_hm, sched_ep_title=''):
    """Finds an episode of the CRo program (resolves UTC/local time, 00:01 and publication only after broadcast day+1)."""
    limit = 30
    offset = 0
    y, m, d = map(int, day_str.split('-'))
    base_date = date(y, m, d)
    prev_day_str = (base_date - timedelta(days=1)).strftime('%Y-%m-%d')
    next_day_str = (base_date + timedelta(days=1)).strftime('%Y-%m-%d')
    valid_days = {prev_day_str, day_str, next_day_str}

    candidates = []
    while True:
        url = (
            CRO_API_BASE
            + f'/shows/{show_id}/episodes?sort=-since&page[limit]={limit}&page[offset]={offset}'
        )
        ep_data = _get_json(url)
        if not ep_data or 'data' not in ep_data:
            break

        items = ep_data['data']
        if not items:
            break

        stop_paging = False
        for itm in items:
            attrs = itm.get('attributes') or {}
            ep_since = attrs.get('since') or ''
            if len(ep_since) < 16:
                continue
            try:
                local_dt = datetime.fromisoformat(ep_since).astimezone()
                ep_day = local_dt.strftime('%Y-%m-%d')
                ep_hm = local_dt.strftime('%Y-%m-%dT%H:%M')
            except Exception:
                ep_day = ep_since[:10]
                ep_hm = ep_since[:16]

            if ep_day in valid_days:
                candidates.append((ep_day, ep_hm, itm))

            if ep_day < prev_day_str:
                stop_paging = True

        if stop_paging:
            break

        total = (ep_data.get('meta') or {}).get('count', 0)
        offset += limit
        if offset >= total:
            break

    if not candidates:
        return []

    # 1. Exact match to date and minute (regular live/recorded shows)
    exact = [itm for _, ep_hm, itm in candidates if ep_hm == since_hm]
    if exact:
        return exact

    # 2. Match on the name of a specific work in the +-1 day window (100% hit for Read on)
    if sched_ep_title:
        by_title = [
            itm for _, _, itm in candidates
            if ((itm.get('attributes') or {}).get('title') or '').strip() == sched_ep_title
        ]
        if by_title:
            return [by_title[0]]

    # 3. Agree on a class on a given day
    by_hour = [itm for _, ep_hm, itm in candidates if ep_hm[:13] == since_hm[:13]]
    if by_hour:
        return by_hour

    # 4. For late evening programs (>= 20:00) with 00:01 publication, we will first try day+1, then day
    try:
        sched_hour = int(since_hm[11:13])
    except ValueError:
        sched_hour = 0

    if sched_hour >= 20:
        next_day_items = [itm for ep_day, _, itm in candidates if ep_day == next_day_str]
        if next_day_items:
            return [next_day_items[-1]]

    same_day_items = [itm for ep_day, _, itm in candidates if ep_day == day_str]
    if same_day_items:
        same_day_items.sort(key=lambda i: (i.get('attributes') or {}).get('since') or '', reverse=True)
        return [same_day_items[0]]

    return []



def _resolve_cro(channel, label, icon, day_str, start_time, kind='play'):
    stat_uuid = _find_cro_station_uuid(channel)
    if not stat_uuid:
        return None

    since_hm = f'{day_str}T{start_time}'
    sched_url = CRO_API_BASE + f'/schedule-day?filter[day]={day_str}&filter[stations.id]={stat_uuid}'
    sched_data = _get_json(sched_url)
    if not sched_data or 'data' not in sched_data:
        return None

    entries = sched_data['data']
    # We are looking for the corresponding item in the broadcast scheme
    candidates = [
        i for i in entries
        if (i.get('attributes', {}).get('since') or '')[:16] == since_hm
        and (
            (i.get('attributes', {}).get('mirroredShow') or {}).get('title') == label
            or i.get('attributes', {}).get('title') == label
        )
    ]
    if not candidates:
        candidates = [
            i for i in entries
            if (i.get('attributes', {}).get('since') or '')[:13] == since_hm[:13]
            and (
                (i.get('attributes', {}).get('mirroredShow') or {}).get('title') == label
                or i.get('attributes', {}).get('title') == label
            )
        ]
    if not candidates:
        candidates = [
            i for i in entries
            if (i.get('attributes', {}).get('since') or '')[:16] == since_hm
        ]

    if not candidates:
        notify(LANG(30207), xbmcgui.NOTIFICATION_WARNING)
        return None

    ep_sched = candidates[0]
    attrs = ep_sched.get('attributes') or {}

    # Checking if the show has already ended
    till = (attrs.get('till') or '')[:16]
    now_str = f"{xbmc.getInfoLabel('System.Date(yyyy-mm-dd)')}T{xbmc.getInfoLabel('System.Time(hh:mm)')}"
    if till and till >= now_str:
        notify(LANG(30208), xbmcgui.NOTIFICATION_INFO)
        return None

    # Get the show_id from relationships (mirroredShow or show), attributes or by looking up the name
    show_id = None
    rels = ep_sched.get('relationships') or {}
    for rel_key in ('mirroredShow', 'show'):
        rel_data = (rels.get(rel_key) or {}).get('data')
        if isinstance(rel_data, dict) and rel_data.get('id'):
            show_id = rel_data['id']
            break

    if not show_id:
        attr_show = (attrs.get('mirroredShow') or {}).get('data')
        if isinstance(attr_show, dict) and attr_show.get('id'):
            show_id = attr_show['id']

    if not show_id:
        candidate_titles = [
            (attrs.get('mirroredShow') or {}).get('title'),
            attrs.get('title'),
            label,
        ]
        show_id = _find_cro_show_id_by_title(stat_uuid, candidate_titles)

    if not show_id:
        notify(LANG(30208), xbmcgui.NOTIFICATION_WARNING)
        return None

    # 1. We will try a direct link to a specific episode (mirroredEpisode)
    episodes = []
    rel_ep = ((ep_sched.get('relationships') or {}).get('mirroredEpisode') or {}).get('data')
    if isinstance(rel_ep, dict) and rel_ep.get('id'):
        direct_ep = _get_json(CRO_API_BASE + f"/episodes/{rel_ep['id']}")
        if direct_ep and isinstance(direct_ep.get('data'), dict):
            episodes = [direct_ep['data']]

    # 2. If there is no direct link, we search in the episodes of the show by date and title of the episode
    if not episodes:
        sched_ep_title = (attrs.get('title') or '').strip()
        episodes = _find_cro_episodes_for_date(show_id, day_str, since_hm, sched_ep_title)

    results = []
    for epi in episodes:
        e_attrs = epi.get('attributes') or {}
        descr = _strip_html(e_attrs.get('description'))
        ep_title = e_attrs.get('title') or label
        part = e_attrs.get('part') or 0
        total_parts = (e_attrs.get('mirroredSerial') or {}).get('totalParts') or 0
        asset_url = (e_attrs.get('asset') or {}).get('url')
        if asset_url:
            icon = asset_url

        al = _select_cro_audiolink(e_attrs.get('audioLinks') or [], for_play=(kind == 'play'))
        if al and al.get('url'):
            #aired_str = (e_attrs.get('since') or '')[:16].replace('T', ' ')
            aired_str = _format_local_dt(e_attrs.get('since'))
            results.append((al['url'], ep_title, aired_str, descr, part, total_parts))

    results.sort(key=lambda x: (x[1], x[4]))
    return (label, channel, icon, results) if results else None


def resolve_epg_item(kind='play'):
    """Main entry point from context menu in EPG."""
    if hasattr(sys, 'listitem') and sys.listitem.getPath() != xbmc.getInfoLabel('ListItem.FolderPath'):
        xbmcgui.Dialog().ok(ADDON_NAME, 'Tuto akci lze spustit pouze z programového průvodce (EPG).')
        return None

    label = xbmc.getInfoLabel('ListItem.Label')
    icon = xbmc.getInfoLabel('ListItem.Icon')
    channel = xbmc.getInfoLabel('ListItem.ChannelName')
    day_str = parse_kodi_date(xbmc.getInfoLabel('ListItem.Date'), xbmc.getInfoLabel('ListItem.StartDate'))
    start_time = parse_kodi_time(xbmc.getInfoLabel('ListItem.StartTime'))

    if not channel or not day_str or not start_time:
        return None

    # We will find out whether the channel belongs to STVR or CRo
    stvr_stations = StvrProvider().get_stations()
    stvr_match = next((s for s in stvr_stations if s.name == channel), None)

    if stvr_match:
        # TODO: We will complete the STVR archive endpoint after verifying the documentation
        notify(LANG(30210), xbmcgui.NOTIFICATION_INFO)
        return None

    return _resolve_cro(channel, label, icon, day_str, start_time, kind=kind)
