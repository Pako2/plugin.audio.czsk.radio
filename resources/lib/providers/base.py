# -*- coding: utf-8 -*-
# resources/lib/providers/base.py
from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Tuple
from ..models import Station, ProgramItem, Category, Show, Episode


class BaseProvider(ABC):
    provider_id: str = ""

    @abstractmethod
    def get_stations(self) -> List[Station]:
        """Returns a list of all stations of the given broadcaster."""
        pass

    @abstractmethod
    def get_now_playing(self) -> Dict[str, ProgramItem]:
        """Returns a map of {station_id: ProgramItem} for currently broadcast programs."""
        pass

    def get_categories(self) -> List[Category]:
        """Returns a list of categories / topics of the archive."""
        return []

    def get_shows(
        self,
        station_id: Optional[str] = None,
        category_id: Optional[str] = None,
        page: int = 1,
        limit: int = 50,
    ) -> Tuple[List[Show], bool]:
        """Returns (show_list, has_more) by station or category filter."""
        return [], False

    def get_episodes(
        self,
        show_id: str,
        sort: str = "desc",
        page: int = 1,
        limit: int = 50,
    ) -> Tuple[List[Episode], bool]:
        """Returns (episode_list, has_more) for the given show."""
        return [], False

    def search(
        self,
        query: str,
        limit: int = 25,
    ) -> Tuple[List[Show], List[Episode]]:
        """Searches for shows and episodes based on the entered query."""
        return [], []

    def get_shows_by_letter(self, letter: str) -> List[Show]:
        """Returns a list of shows starting with the given letter (or '0-9')."""
        return []
