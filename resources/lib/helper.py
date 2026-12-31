# -*- coding: utf-8 -*-
# resources/helper.py

import xbmc
import xbmcaddon
from xbmcvfs import translatePath
from os import listdir, remove
from os.path import join, exists
from PIL import Image
import re
from functools import lru_cache
from datetime import timezone, timedelta, datetime as dt 
ADDON = xbmcaddon.Addon()
PROFILE_DIR = translatePath(ADDON.getAddonInfo('profile'))
TEMP_DATE_TIME = re.compile(r"\(\d{1,2}\.\d{1,2}\.\d{4}\s+\d{1,2}:\d{2}\)$")
ALPHA = 0.85
ZONE_SUMMER = timezone(timedelta(hours=2))
ZONE_WINTER = timezone(timedelta(hours=1))

def _ends_with_date_and_time(name: str) -> bool:
    return bool(TEMP_DATE_TIME.search(name))

@lru_cache(maxsize=None)
def _dst_range(year: int):
    march = dt(year, 3, 31, 1, 0, tzinfo=timezone.utc)
    start = march - timedelta(days=(march.weekday() + 1) % 7)
    october = dt(year, 10, 31, 1, 0, tzinfo=timezone.utc)
    _end = october - timedelta(days=(october.weekday() + 1) % 7)
    return start, _end

def _utc_to_prague(utc_string: str) -> str:
    if not utc_string.endswith("Z"):
        return utc_string
    dt_utc = dt.fromisoformat(utc_string[:-1] + "+00:00")
    start, _end = _dst_range(dt_utc.year)
    zone = ZONE_SUMMER if start <= dt_utc < _end else ZONE_WINTER
    return dt_utc.astimezone(zone).isoformat(timespec="seconds")

def _format_pub_date(iso_str: str) -> str:
    if not iso_str:
        return ""
    iso_str = _utc_to_prague(iso_str)
    try:
        dt_ = dt.fromisoformat(iso_str)
        return dt_.strftime("%d.%m.%Y %H:%M")
    except Exception:
        return iso_str[:10]

def _get_dimmed_fanart():
    # The name of the target file with the current ALPHA parameter (eg fanart_dim_85.jpg)
    target_filename = f"fanart_dim_{str(ALPHA).replace('0.','')}.jpg"
    target_path = join(PROFILE_DIR, target_filename)
    # 1. If the current version already exists, we will immediately return it
    if exists(target_path):
        return target_path
    # 2. Otherwise, we will delete any older versions with different parameters
    for fname in listdir(PROFILE_DIR):
        if fname.startswith("fanart_dim_") and fname.endswith(".jpg"):
            try:
                remove(join(PROFILE_DIR, fname))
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