# -*- coding: utf-8 -*-
# playarch_runner.py
import xbmc
import xbmcgui
from resources.lib.epg_resolver import resolve_epg_item


def run():
    res = resolve_epg_item(kind='play')
    if not res:
        return

    _label, channel, icon, plist = res
    if not plist:
        return

    playlist = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
    playlist.clear()

    for audio_url, ep_title, aired_str, descr, part, total in plist:
        display_title = f'{channel} {aired_str}'
        artist_text = ep_title if part == 0 else f'{ep_title} {part}/{total}'

        li = xbmcgui.ListItem(label=display_title)
        info = li.getMusicInfoTag()
        info.setTitle(display_title)
        info.setArtist(artist_text)
        info.setAlbum(descr)
        li.setArt({'thumb': icon, 'icon': icon})
        li.setMimeType('audio/mpeg')
        playlist.add(audio_url, listitem=li)

    xbmc.Player().play(playlist)


if __name__ == '__main__':
    run()
