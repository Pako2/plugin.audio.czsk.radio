# -*- coding: utf-8 -*-
#resources/lib/pvr_gen.py
import os
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from xml.dom import minidom
import xbmc
import xbmcaddon
import xbmcvfs
from xbmcgui import Dialog
from .stations_filter import filter_visible_stations

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo('id')
ADDON_NAME = ADDON.getAddonInfo('name')
PROFILE_DIR = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))

DEFAULT_M3U_PATH = os.path.join(PROFILE_DIR, 'playlist.m3u8')
DEFAULT_EPG_PATH = os.path.join(PROFILE_DIR, 'epg.xml')

def LANG(id):
    return ADDON.getLocalizedString(id)

def _ensure_profile_dir():
    if not xbmcvfs.exists(PROFILE_DIR):
        xbmcvfs.mkdirs(PROFILE_DIR)

def _get_days_range():
    try:
        past_days = int(ADDON.getSetting('epg_past_days') or 7)
    except ValueError:
        past_days = 7
    try:
        future_days = int(ADDON.getSetting('epg_future_days') or 7)
    except ValueError:
        future_days = 7
    today = datetime.now().date()
    return [today + timedelta(days=i) for i in range(-past_days, future_days + 1)]


def _iso_to_xmltv(iso_str):
    if not iso_str:
        return ''
    try:
        dt = datetime.fromisoformat(iso_str)
        tz = dt.strftime('%z') or '+0100'
        return dt.strftime('%Y%m%d%H%M%S') + ' ' + tz
    except Exception:
        clean = ''.join(c for c in iso_str[:19] if c.isdigit())
        tz_part = iso_str[19:].replace(':', '').strip() or '+0100'
        return f'{clean} {tz_part}'


def _clean_stvr_overlaps(items):
    """Adds length to zero blocks, aligns overlaps and fills gaps within 60 min in STVR."""
    if not items:
        return []
    valid = [i for i in items if i.get('start') and i.get('stop') and i['start'] <= i['stop']]
    valid.sort(key=lambda x: x['stop'], reverse=True)
    valid.sort(key=lambda x: x['start'])

    # 1. We stretch items with zero length (start == stop) to the beginning of the following
    for idx in range(len(valid)):
        if valid[idx]['start'] == valid[idx]['stop']:
            if idx + 1 < len(valid) and valid[idx + 1]['start'] > valid[idx]['start']:
                valid[idx]['stop'] = valid[idx + 1]['start']

    valid = [i for i in valid if i['start'] < i['stop']]
    valid.sort(key=lambda x: x['stop'], reverse=True)
    valid.sort(key=lambda x: x['start'])

    # 2. Removing nested blocks and trimming partial overlaps
    cleaned = []
    for cur in valid:
        if not cleaned:
            cleaned.append(cur)
            continue

        prev = cleaned[-1]
        if cur['start'] >= prev['start'] and cur['stop'] <= prev['stop']:
            continue

        if cur['start'] < prev['stop']:
            prev['stop'] = cur['start']
            if prev['stop'] <= prev['start']:
                cleaned.pop()

        cleaned.append(cur)

    # 3. Filling gaps within 60 minutes between consecutive items
    for idx in range(len(cleaned) - 1):
        try:
            t_stop = datetime.fromisoformat(cleaned[idx]['stop'])
            t_next = datetime.fromisoformat(cleaned[idx + 1]['start'])
            gap = (t_next - t_stop).total_seconds()
            if 0 < gap <= 3600:
                cleaned[idx]['stop'] = cleaned[idx + 1]['start']
        except Exception:
            pass

    return cleaned


def _clean_cro_overlaps(items):
    """It will remove nested messages/blocks in EPG ČRo and keep the main long programs."""
    if not items:
        return []
    # Stable gearing: primarily an upward start, with the same start a longer stop first
    items.sort(key=lambda x: x['stop'], reverse=True)
    items.sort(key=lambda x: x['start'])

    cleaned = []
    for cur in items:
        if not cleaned:
            cleaned.append(cur)
            continue

        prev = cleaned[-1]
        # 1. The item is entirely nested inside the previous main item -> discard
        if cur['start'] >= prev['start'] and cur['stop'] <= prev['stop']:
            continue

        # 2. Partial overlap at the end of the previous show -> trim the end of the previous one
        if cur['start'] < prev['stop']:
            prev['stop'] = cur['start']
            if prev['stop'] <= prev['start']:
                cleaned.pop()

        cleaned.append(cur)

    return cleaned



def _group_label(provider, group):
    if provider == 'cro':
        return LANG(30179) if group == 'regional' else LANG(30180)
    if provider == 'stvr':
        return LANG(30181)
    return LANG(30182)


def write_playlist(stations, output_path=None):
    stations = filter_visible_stations(stations)
    if not stations:
        return 'ERROR 1: No stations available'
    _ensure_profile_dir()
    target_path = output_path or DEFAULT_M3U_PATH

    lines = ['#EXTM3U']
    for idx, st in enumerate(stations, start=1):
        if st.id == 'cro:webik':
            continue
        grp = _group_label(st.provider, st.group)
        logo = st.logo or ''
        lines.append(
            f'#EXTINF:-1 tvg-chno="{idx}" tvg-name="{st.name}" '
            f'tvg-id="{st.id}" tvg-logo="{logo}" group-title="{grp}" radio="true",{st.name}'
        )
        lines.append(st.stream_url)

    with open(target_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return '1'


def write_epg(stations, cro_provider, stvr_provider, output_path=None):
    stations = filter_visible_stations(stations)
    if not stations:
        return 'ERROR 1: No stations available'
    _ensure_profile_dir()
    target_path = output_path or DEFAULT_EPG_PATH
    dates = _get_days_range()

    impl = minidom.getDOMImplementation()
    doc = impl.createDocument(None, 'tv', None)
    root = doc.documentElement
    root.setAttribute('generator-info-name', ADDON_ID)

    #valid_stations = [st for st in stations if st.id != 'cro:webik']
    valid_stations = stations
    for st in valid_stations:
        lang = 'cs' if st.provider == 'cro' else 'sk'
        ch_node = doc.createElement('channel')
        ch_node.setAttribute('id', st.id)

        disp_node = doc.createElement('display-name')
        disp_node.setAttribute('lang', lang)
        disp_node.appendChild(doc.createTextNode(st.name))
        ch_node.appendChild(disp_node)

        if st.logo:
            icon_node = doc.createElement('icon')
            icon_node.setAttribute('src', st.logo)
            ch_node.appendChild(icon_node)

        root.appendChild(ch_node)

    # Parallel download of CRo daily schemes
    t0 = datetime.now()
    cro_days_data = []
    if any(st.provider == 'cro' for st in valid_stations):
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(cro_provider.get_schedule_day, dates))
            cro_days_data = [r for r in results if r]
    xbmc.log(
        f'[ČRo & STVR] EPG ČRo staženo ({len(cro_days_data)}/{len(dates)} dnů) za {(datetime.now() - t0).total_seconds():.1f}s',
        xbmc.LOGINFO
    )

    # Parallel download of STVR daily charts
    t1 = datetime.now()
    stvr_stations = [st for st in valid_stations if st.provider == 'stvr']
    stvr_map = {st.id: [] for st in stvr_stations}
    if stvr_stations:
        # Prefetching the slug -> numeric ID mapping once before threads
        stvr_provider.get_stations()
        tasks = [(st.id, d) for st in stvr_stations for d in dates]

        def _fetch_stvr(pair):
            st_id, d = pair
            return st_id, stvr_provider.get_schedule_day(st_id, d)

        with ThreadPoolExecutor(max_workers=4) as pool:
            for st_id, day_list in pool.map(_fetch_stvr, tasks):
                if day_list:
                    stvr_map[st_id].extend(day_list)
    xbmc.log(
        f'[ČRo & STVR] EPG STVR staženo ({sum(len(v) for v in stvr_map.values())} pořadů) za {(datetime.now() - t1).total_seconds():.1f}s',
        xbmc.LOGINFO
    )


    total_programmes = 0
    for st in valid_stations:
        lang = 'cs' if st.provider == 'cro' else 'sk'
        prog_items = []

        if st.provider == 'cro':
            raw_code = st.id.split(':', 1)[1]
            raw_items = []
            for day_map in cro_days_data:
                for item in day_map.get(raw_code, []):
                    edition = item.get('edition') or {}
                    serial = item.get('serial') or {}
                    meta = {
                        'provider': 'cro',
                        'station_id': st.id,
                        'since': item.get('since'),
                        'till': item.get('till'),
                        'edition_id': edition.get('id'),
                        'serial_id': serial.get('id'),
                        'archive': edition.get('archive'),
                    }
                    raw_items.append({
                        'title': item.get('title') or '',
                        'description': item.get('description') or '',
                        'icon': edition.get('asset') or '',
                        'start': item.get('since') or '',
                        'stop': item.get('till') or '',
                        'meta': meta,
                    })
            prog_items = _clean_cro_overlaps(raw_items)

        elif st.provider == 'stvr':
            raw_stvr = []
            for item in stvr_map.get(st.id, []):
                images = item.get('images') or []
                img_url = images[0].get('url', '') if images and isinstance(images[0], dict) else ''
                desc_parts = [p for p in (item.get('synopsis'), item.get('description')) if p]
                meta = {
                    'provider': 'stvr',
                    'station_id': st.id,
                    'prog_id': item.get('id'),
                    'legacy_id': item.get('legacy_id'),
                    'date': item.get('date'),
                    'since': item.get('datetime_start'),
                }
                raw_stvr.append({
                    'title': item.get('name') or '',
                    'description': '\n'.join(desc_parts),
                    'icon': img_url,
                    'start': item.get('datetime_start') or '',
                    'stop': item.get('datetime_stop') or '',
                    'meta': meta,
                })
            prog_items = _clean_stvr_overlaps(raw_stvr)


        for p in prog_items:
            start_xml = _iso_to_xmltv(p['start'])
            stop_xml = _iso_to_xmltv(p['stop'])
            if not start_xml or not stop_xml:
                continue

            prg_node = doc.createElement('programme')
            prg_node.setAttribute('start', start_xml)
            prg_node.setAttribute('stop', stop_xml)
            prg_node.setAttribute('channel', st.id)

            title_node = doc.createElement('title')
            title_node.setAttribute('lang', lang)
            title_node.appendChild(doc.createTextNode(p['title']))
            prg_node.appendChild(title_node)

            if p['description']:
                desc_node = doc.createElement('desc')
                desc_node.setAttribute('lang', lang)
                desc_node.appendChild(doc.createTextNode(p['description']))
                prg_node.appendChild(desc_node)

            if p['icon']:
                icon_node = doc.createElement('icon')
                icon_node.setAttribute('src', p['icon'])
                prg_node.appendChild(icon_node)

            ep_node = doc.createElement('episode-num')
            ep_node.setAttribute('system', 'czsk_meta')
            ep_node.appendChild(doc.createTextNode(json.dumps(p['meta'], ensure_ascii=False)))
            prg_node.appendChild(ep_node)

            root.appendChild(prg_node)
            total_programmes += 1

    if total_programmes == 0:
        return 'ERROR 2: No EPG data fetched'

    with open(target_path, 'w', encoding='utf-8') as f:
        doc.writexml(f, addindent='    ', newl='\n', encoding='utf-8')

    if ADDON.getSetting('notif') not in (True, 'true'):
        return  '1'
    icon = ADDON.getAddonInfo('icon')
    Dialog().notification(ADDON_NAME, LANG(30211), icon, 4500)

    return '1'
