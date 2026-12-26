# -*- coding: utf-8 -*-
# resources/lib/favorites_db.py
import os
import sqlite3
import time
from typing import Dict, List, Optional

import xbmc
import xbmcaddon
import xbmcvfs

from .models import Show


def _get_db_path() -> str:
    addon = xbmcaddon.Addon()
    profile_dir = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
    if not os.path.exists(profile_dir):
        os.makedirs(profile_dir, exist_ok=True)
    return os.path.join(profile_dir, "favorites.db")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_get_db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS favorites (
            show_id TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            image TEXT DEFAULT '',
            station_name TEXT DEFAULT '',
            added_at INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS show_prefs (
            show_id TEXT PRIMARY KEY,
            sort_order TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


# ------------------------------------------------------------------
# Favorite shows
# ------------------------------------------------------------------

def is_favorite(show_id: str) -> bool:
    if not show_id:
        return False
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM favorites WHERE show_id = ?",
                (show_id,),
            ).fetchone()
            return row is not None
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] DB is_favorite chyba: {e}", xbmc.LOGWARNING)
        return False


def get_favorite_ids() -> set:
    try:
        with _connect() as conn:
            rows = conn.execute("SELECT show_id FROM favorites").fetchall()
            return {r["show_id"] for r in rows}
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] DB get_favorite_ids chyba: {e}", xbmc.LOGWARNING)
        return set()


def add_favorite(
    show_id: str,
    provider: str,
    title: str,
    description: str = "",
    image: str = "",
    station_name: str = "",
):
    if not show_id or not title:
        return
    try:
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO favorites (show_id, provider, title, description, image, station_name, added_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(show_id) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    image = excluded.image,
                    station_name = excluded.station_name
                """,
                (show_id, provider, title, description, image, station_name, int(time.time())),
            )
            conn.commit()
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] DB add_favorite chyba: {e}", xbmc.LOGWARNING)


def remove_favorite(show_id: str):
    if not show_id:
        return
    try:
        with _connect() as conn:
            conn.execute("DELETE FROM favorites WHERE show_id = ?", (show_id,))
            conn.commit()
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] DB remove_favorite chyba: {e}", xbmc.LOGWARNING)


def list_favorites() -> List[Show]:
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT show_id, provider, title, description, image, station_name "
                "FROM favorites ORDER BY title COLLATE NOCASE ASC"
            ).fetchall()
            result: List[Show] = []
            for r in rows:
                sid = r["show_id"]
                slug = sid.split(":", 1)[-1] if ":" in sid else sid
                result.append(
                    Show(
                        id=sid,
                        provider=r["provider"],
                        title=r["title"],
                        description=r["description"] or "",
                        image=r["image"] or "",
                        station_name=r["station_name"] or "",
                        slug=slug,
                    )
                )
            return result
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] DB list_favorites chyba: {e}", xbmc.LOGWARNING)
        return []


# ------------------------------------------------------------------
# Custom sorting of episodes for a specific show (ASC / DESC)
# ------------------------------------------------------------------

def get_show_sort(show_id: str, default: str = "desc") -> str:
    if not show_id:
        return default
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT sort_order FROM show_prefs WHERE show_id = ?",
                (show_id,),
            ).fetchone()
            if row and row["sort_order"] in ("asc", "desc"):
                return row["sort_order"]
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] DB get_show_sort chyba: {e}", xbmc.LOGWARNING)
    return default


def set_show_sort(show_id: str, sort_order: str):
    if not show_id or sort_order not in ("asc", "desc"):
        return
    try:
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO show_prefs (show_id, sort_order)
                VALUES (?, ?)
                ON CONFLICT(show_id) DO UPDATE SET sort_order = excluded.sort_order
                """,
                (show_id, sort_order),
            )
            conn.commit()
    except Exception as e:
        xbmc.log(f"[ČRo & STVR] DB set_show_sort chyba: {e}", xbmc.LOGWARNING)


def get_all_show_sorts() -> Dict[str, str]:
    try:
        with _connect() as conn:
            rows = conn.execute("SELECT show_id, sort_order FROM show_prefs").fetchall()
            return {r["show_id"]: r["sort_order"] for r in rows}
    except Exception:
        return {}
