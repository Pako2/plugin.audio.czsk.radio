# -*- coding: utf-8 -*-
# service_runner.py

import json
import time
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs
import os
import time
from datetime import timezone, timedelta, datetime as dt

from resources.lib import pvr_gen
from resources.lib.providers.cro import CroProvider
from resources.lib.providers.stvr import StvrProvider
from resources.lib.helper import _get_dimmed_fanart, _format_pub_date, _ends_with_date_and_time


ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")

PROVIDERS = {
    "cro": CroProvider(),
    "stvr": StvrProvider(),
}

# Generic slogans in streams (especially STVR) that should not be considered a track
GENERIC_ICY_TITLES = {
    "kazdym slovom vyladene",
    "radost pocuvat",
    "radio slovensko",
    "radio regina",
    "radio patria",
    "radio litera",
}

def check_and_update_pvr(addon):
    settings = ADDON.getSettings()
    if not settings.getBool('auto_pvr_gen'):
        return
        
    raw_path = settings.getString('output_folder')
    real_path = xbmcvfs.translatePath(raw_path)

    if xbmcvfs.exists(real_path):
        pvr_path = os.path.join(real_path, 'playlist.m3u8')
        epg_path = os.path.join(real_path, 'epg.xml')
    else:
        pvr_path = pvr_gen.DEFAULT_EPG_PATH
        epg_path = pvr_gen.DEFAULT_M3U_PATH
    try:
        interval_sec = int(addon.getSetting('auto_pvr_hours') or 12) * 3600
    except ValueError:
        interval_sec = 12 * 3600

    need_update = False
    if not os.path.exists(pvr_path) or not os.path.exists(epg_path):
        need_update = True
    else:
        age = time.time() - os.path.getmtime(pvr_path)
        if age >= interval_sec:
            need_update = True

    if need_update:
        xbmc.log('[ČRo & STVR] Spoustim generovani PVR playlistu a EPG...', xbmc.LOGINFO)
        cro = CroProvider()
        stvr = StvrProvider()
        stations = cro.get_stations() + stvr.get_stations()
        if stations:
            pvr_gen.write_playlist(stations, pvr_path)
            pvr_gen.write_epg(stations, cro, stvr, epg_path)
            xbmc.log('[ČRo & STVR] Generovani PVR dokonceno.', xbmc.LOGINFO)

class ArchivePlayer(xbmc.Player):
    def __init__(self, win: xbmcgui.Window, monitor: xbmc.Monitor):
        super().__init__()
        self.win = win
        self.monitor = monitor
        self._last_started_url = ""
        self.last_known_fullscreen = False

    def onPlayBackStarted(self):
        self.last_known_fullscreen = False
        try:
            self._last_started_url = self.getPlayingFile() or ""
        except Exception:
            self._last_started_url = ""

    def onAVStarted(self):
        self.last_known_fullscreen = False
        try:
            self._last_started_url = self.getPlayingFile() or ""
        except Exception:
            self._last_started_url = ""

    def onPlayBackStopped(self):
        # If the user manually stops playback (X key), we cancel any pending transition.
        self._last_started_url = ""
        self.win.clearProperty("czsk_radio.pending_next_page")
        self.win.clearProperty("czsk_radio.next_page_ctx")

    def onPlayBackEnded(self):
        # Check whether the last episode on the page has finished playing
        raw_ctx = self.win.getProperty("czsk_radio.next_page_ctx")
        if raw_ctx and self._last_started_url:
            ctx = json.loads(raw_ctx)
            if ctx.get("trigger_url") == self._last_started_url:
                was_fullscreen = self.last_known_fullscreen
                self.win.setProperty("czsk_radio.pending_next_page", json.dumps({
                    "run_at": time.monotonic() + 0.5,
                    "was_fullscreen": was_fullscreen,
                }))

    def _load_and_play_next_page(self, was_fs):
        raw_ctx = self.win.getProperty("czsk_radio.next_page_ctx")
        try:
            ctx = json.loads(raw_ctx)
        except Exception:
            self.win.clearProperty("czsk_radio.next_page_ctx")
            return

        trigger_url = ctx.get("trigger_url", "")
        if trigger_url and self._last_started_url != trigger_url:
            # She finished only the penultimate episode, the last one hasn't played yet -> we'll keep waiting
            return

        self.win.clearProperty("czsk_radio.next_page_ctx")

        provider_id = ctx.get("provider", "")
        show_id = ctx.get("show_id", "")
        show_title = ctx.get("show_title", "")
        show_image = ctx.get("show_image", "")
        sort = ctx.get("sort", "desc")
        page = int(ctx.get("page") or 2)
        limit = int(ctx.get("limit") or 50)

        provider = PROVIDERS.get(provider_id)
        if not provider or not show_id:
            return

        #xbmc.log(
        #    f"[ČRo & STVR] Automatický přechod na stránku {page} pořadu {show_id}",
        #    xbmc.LOGINFO,
        #)

        episodes, has_more = provider.get_episodes(
            show_id=show_id,
            sort=sort,
            page=page,
            limit=limit,
        )
        if not episodes:
            return

        playlist = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
        playlist.clear()

        for ep in episodes:
            ep_thumb = ep.image or show_image or ADDON.getAddonInfo("icon")
            effective_show = ep.show_title or show_title

            date_str = _format_pub_date(ep.published_at)
            label = ep.title
            if not _ends_with_date_and_time(label):
                if ep.part:
                    label += f" ({ep.part}/{ep.total_parts})"
                if date_str:
                    label += f" ({date_str})"

            li = xbmcgui.ListItem(label=label, path=ep.audio_url)
            li.setProperty("IsPlayable", "true")
            li.setArt({
                "icon": ep_thumb,
                "thumb": ep_thumb,
                "poster": ep_thumb,
                "fanart": _get_dimmed_fanart(),
            })
            info = li.getMusicInfoTag()
            info.setTitle(label)
            if effective_show:
                info.setAlbum(effective_show)
                info.setArtist(effective_show)
            if ep.duration > 0:
                info.setDuration(ep.duration)
            if ep.description:
                info.setComment(ep.description)

            playlist.add(url=ep.audio_url, listitem=li)

        # If there is another page after this one, we will prepare it for the last part of the new playlist
        if has_more:
            next_ctx = dict(ctx)
            next_ctx["trigger_url"] = episodes[-1].audio_url
            next_ctx["page"] = page + 1
            self.win.setProperty("czsk_radio.next_page_ctx", json.dumps(next_ctx))

        first_ep = episodes[0]
        first_thumb = first_ep.image or show_image or ADDON.getAddonInfo("icon")
        self.win.setProperty("czsk_radio.active_station", json.dumps({
            "id": "archive",
            "provider": "archive",
            "name": first_ep.show_title or show_title or first_ep.title,
            "stream_url": first_ep.audio_url,
            "logo": first_thumb,
            "use_icy": False,
        }))

        # We only update the list if the list window is actually open in the foreground
        is_list_active = xbmc.getCondVisibility("Window.IsActive(music) | Window.IsActive(videos)")
        folder_path = xbmc.getInfoLabel("Container.FolderPath") or ""

        if is_list_active and folder_path.startswith(f"plugin://{ADDON_ID}/") and "action=episodes_list" in folder_path:
            from urllib.parse import urlencode
            new_url = f"plugin://{ADDON_ID}/?" + urlencode({
                "action": "episodes_list",
                "provider": provider_id,
                "show_id": show_id,
                "show_title": show_title,
                "show_image": show_image,
                "sort": sort,
                "page": page,
            })
            xbmc.executebuiltin(f"Container.Update({new_url},replace)")

        self.play(playlist)

        # If the user was previously in full-screen mode, we will return them to that state after starting a new playlist
        if was_fs:
            monitor = xbmc.Monitor()
            for _ in range(50):
                if monitor.abortRequested():
                    break
                if xbmc.getCondVisibility("Window.IsActive(visualisation) | Window.IsActive(fullscreenvideo)"):
                    break
                is_busy = xbmc.getCondVisibility("Window.IsActive(busydialog) | Window.IsActive(busydialognocancel)")
                if self.isPlaying() and not is_busy:
                    xbmc.sleep(250)
                    res = xbmc.executeJSONRPC(json.dumps({
                        "jsonrpc": "2.0",
                        "method": "GUI.SetFullscreen",
                        "params": {"fullscreen": True},
                        "id": 1
                    }))
                    if '"error"' not in res:
                        break
                xbmc.sleep(200)

def _get_highlight_color() -> str:
    val = (xbmcaddon.Addon().getSetting("highlight_color") or "").strip()
    return val if len(val) == 8 else "FF00FFF0"

class RadioMonitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.win = xbmcgui.Window(10000)
        self.player = ArchivePlayer(self.win, self)
        self._last_station_id = ""
        self._current_prog_end = 0
        self._last_prog_title = ""
        self._initial_icy = None
        self._last_pvr_check = 0

    def _get_active_station(self) -> dict:
        raw = self.win.getProperty("czsk_radio.active_station")
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except Exception:
            return {}

    def _is_playing_our_stream(self, station: dict) -> bool:
        if not self.player.isPlayingAudio() or not station:
            return False
        try:
            playing_file = self.player.getPlayingFile()
            return bool(playing_file and playing_file == station.get("stream_url"))
        except Exception:
            return False

    def _should_keep_icy(self, station: dict) -> bool:
        if not station.get("use_icy"):
            return False
        icy_title = (xbmc.getInfoLabel("MusicPlayer.Title") or "").strip()
        if not icy_title:
            return False
        low = icy_title.lower()
        st_name = station.get("name", "").lower()
        if low == st_name or st_name in low or low in GENERIC_ICY_TITLES:
            return False
        if self._last_prog_title and icy_title == self._last_prog_title:
            return False

        if self._initial_icy is None:
            self._initial_icy = icy_title
            return False
        return icy_title != self._initial_icy

    def _update_player_metadata(self, station: dict):
        provider = PROVIDERS.get(station.get("provider", ""))
        if not provider:
            return

        now_map = provider.get_now_playing()
        prog = now_map.get(station.get("id", ""))
        if not prog:
            #self._current_prog_end = int(time.time()) + 10
            self._current_prog_end = int(time.time()) + 2
            return

        #self._current_prog_end = prog.end_ts if prog.end_ts > int(time.time()) else int(time.time()) + 10
        self._current_prog_end = prog.end_ts if prog.end_ts > int(time.time()) else int(time.time()) + 2

        keep_icy = self._should_keep_icy(station)
        current_icy = (xbmc.getInfoLabel("MusicPlayer.Title") or "").strip()
        new_title = current_icy if keep_icy else prog.title

        if not keep_icy and new_title == self._last_prog_title:
            return
        try:
            li = xbmcgui.ListItem(path=station.get("stream_url", ""))
            #li = xbmcgui.ListItem(path=self.player.getPlayingFile())
            thumb = prog.image or station.get("logo") or ADDON.getAddonInfo("icon")
            plitem = self.player.getPlayingItem()
            
            li.setArt({
                "thumb": thumb,
                "icon": station.get("logo") or ADDON.getAddonInfo("icon"),
                "fanart": _get_dimmed_fanart(),
            })

            tag = li.getMusicInfoTag()
            t_start = dt.fromtimestamp(prog.start_ts).strftime("%H:%M") if prog.start_ts else ""
            t_end = dt.fromtimestamp(prog.end_ts).strftime("%H:%M") if prog.end_ts else ""
            time_str = f" ({t_start}–{t_end})" if (t_start and t_end) else ""
            hl_color = _get_highlight_color()
            st_name = station.get('name', '')
            label = f"{st_name} » [COLOR={hl_color}]{prog.title}[/COLOR] «{time_str}"
            tag.setTitle(label)
            li.setLabel(label)
            tag.setArtist(prog.description if prog.description else st_name)
            tag.setAlbum(prog.next_info or st_name)
            if prog.description:
                tag.setComment(prog.description)

            if not keep_icy:
                self._last_prog_title = prog.title

            self.player.updateInfoTag(li)
        except Exception:
            pass

    def _check_gui_refresh(self):
        next_ts_str = self.win.getProperty("czsk_radio.next_refresh_ts")
        if not next_ts_str:
            return
        try:
            next_ts = int(next_ts_str)
        except ValueError:
            return

        now = int(time.time())
        if next_ts > 0 and now >= (next_ts + 3):
            folder_path = xbmc.getInfoLabel("Container.FolderPath") or ""
            if folder_path.startswith(f"plugin://{ADDON_ID}/") and "action=live_list" in folder_path:
                self.win.setProperty("czsk_radio.next_refresh_ts", str(now + 10))
                xbmc.executebuiltin("Container.Refresh")

    def run(self):
        while not self.abortRequested():
            now = int(time.time())
            if self.player.isPlaying():
                is_fs = bool(xbmc.getCondVisibility("Window.IsActive(visualisation) | Window.IsActive(fullscreenvideo)"))
                if is_fs != self.player.last_known_fullscreen:
                    self.player.last_known_fullscreen = is_fs

            raw_pending = self.win.getProperty("czsk_radio.pending_next_page")
            if raw_pending:
                task = json.loads(raw_pending)
                if time.monotonic() >= task["run_at"]:
                    # We will delete it immediately so that it doesn't get triggered repeatedly.
                    self.win.clearProperty("czsk_radio.pending_next_page")
                    self.player._load_and_play_next_page(task["was_fullscreen"])

            station = self._get_active_station()

            if self._is_playing_our_stream(station):
                sid = station.get("id", "")
                if sid != self._last_station_id:
                    self._last_station_id = sid
                    self._current_prog_end = 0
                    self._last_prog_title = ""
                    self._initial_icy = None

                if now >= self._current_prog_end:
                    self._update_player_metadata(station)
            else:
                if self._last_station_id:
                    self._last_station_id = ""
                    self._current_prog_end = 0
                    self._last_prog_title = ""
                    self.win.clearProperty("czsk_radio.active_station")
                    self._initial_icy = None

            self._check_gui_refresh()

            if (self._last_pvr_check + 900) < now:
                self._last_pvr_check = now
                check_and_update_pvr(ADDON)

            if self.waitForAbort(0.3):
                break


