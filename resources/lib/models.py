# -*- coding: utf-8 -*-
# resources/lib/models.py
from dataclasses import dataclass
from typing import Optional


@dataclass
class Station:
    id: str                 # e.g., "cro:radiozurnal", "stvr:slovensko"
    provider: str           # "cro" | "stvr"
    group: str              # "allover" | "regional" | "stvr"
    name: str               # "ČRo Radiožurnál", "Rádio Slovensko"
    stream_url: str         # Direct stream URL
    logo: str = ""
    use_icy: bool = False   # True = keep ICY track, False = overwrite with program from API
    ad_hoc: bool = False 


@dataclass
class ProgramItem:
    station_id: str
    title: str
    description: str = ""
    next_info: str = ""
    start_ts: int = 0
    end_ts: int = 0
    image: Optional[str] = None


@dataclass
class Category:
    id: str                 # e.g., "cro:<uuid>", "stvr:20"
    provider: str           # "cro" | "stvr"
    name: str               # Readable category / topic name
    slug: str = ""          # URL slug (crucial for STVR /api/pages/kategoria-podcastu/{slug})
    image: str = ""


@dataclass
class Show:
    id: str                 # e.g., "cro:<uuid>", "stvr:1040"
    provider: str           # "cro" | "stvr"
    title: str              # Name of the show / podcast
    description: str = ""
    image: str = ""
    station_name: str = ""  # Home station name (if available)
    slug: str = ""          # URL slug (crucial for STVR /api/pages/podcast/{slug})


@dataclass
class Episode:
    id: str                 # e.g., "cro:<uuid>", "stvr:129474"
    provider: str           # "cro" | "stvr"
    show_id: str            # ID of the parent program ("cro:<uuid>" or "stvr:1040")
    title: str              # Episode Title
    description: str = ""
    audio_url: str = ""     # Direct URL to the episode's MP3/AAC stream
    duration: int = 0       # Duration in seconds
    published_at: str = ""  # ISO publication date/time (for display and sorting)
    image: str = ""
    show_title: str = ""    # Show title (useful for a favorites aggregator and search)
    part: int = 0           # Number of episode
    total_parts: int = 0    # Total number of parts

