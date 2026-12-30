# -*- coding: utf-8 -*-
# resources/lib/stations_filter.py
import json
import os
from typing import List, Set

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .models import Station

ADDON = xbmcaddon.Addon()

def _get_config_path() -> str:
    
    profile_dir = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    if not os.path.exists(profile_dir):
        os.makedirs(profile_dir, exist_ok=True)
    return os.path.join(profile_dir, "hidden_stations.json")


def get_hidden_station_ids() -> Set[str]:
    path = _get_config_path()
    if not os.path.exists(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return {str(x) for x in data if isinstance(x, str)}
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] Chyba čtení hidden_stations.json: {e}", xbmc.LOGWARNING)
    return set()


def save_hidden_station_ids(hidden_ids: Set[str]):
    path = _get_config_path()
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(sorted(hidden_ids), f, ensure_ascii=False, indent=2)
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] Chyba zápisu hidden_stations.json: {e}", xbmc.LOGWARNING)

def hide_station(station_id: str):
    if not station_id:
        return
    hidden = get_hidden_station_ids()
    hidden.add(station_id)
    save_hidden_station_ids(hidden)

def hide_adhoc():
    hidden = get_hidden_station_ids()
    hidden.add("adhoc")
    save_hidden_station_ids(hidden)

def filter_visible_stations(stations: List[Station]) -> List[Station]:
    hidden = get_hidden_station_ids()
    if not hidden:
        return list(stations)
    return [st for st in stations if st.id not in hidden]


def open_station_selector(stations: List[Station]) -> bool:
    """Opens a multi-select dialog in Kodi to select visible stations. Returns True on save."""
    clean_stations = stations
    if not clean_stations:
        return False

    hidden = get_hidden_station_ids()
    labels: List[str] = [ADDON.getLocalizedString(30125)]
    preselected: List[int] = [0,] if "adhoc" not in hidden else []

    for idx, st in enumerate(clean_stations):
        prefix = "ČRo" if st.provider == "cro" else "STVR"
        labels.append(f"[{prefix}] {st.name}")
        if st.id not in hidden:
            preselected.append(idx+1)

    selected = xbmcgui.Dialog().multiselect(
        ADDON.getLocalizedString(30183),
        labels,
        preselect=preselected,
    )
    if selected is None:
        return False

    selected_set = set(selected)
    xbmc.log("################### selected_set = {}".format(selected_set), xbmc.LOGINFO)
    new_hidden = {
        st.id for idx, st in enumerate(clean_stations)
        if idx+1 not in selected_set
    }
    if 0 not in selected_set:
        new_hidden.add("adhoc")
    save_hidden_station_ids(new_hidden)
    return True
