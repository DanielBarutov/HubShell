"""Известные игры, время запуска которых подтверждается на сервере."""

from __future__ import annotations

GAME_CATALOG: dict[str, str] = {
    "cs2": "CS2",
    "dota2": "Dota 2",
    "valorant": "Valorant",
    "lol": "League of Legends",
    "gta5": "GTA V",
    "apex": "Apex Legends",
    "pubg": "PUBG",
    "wow": "World of Warcraft",
}


def is_known_game(game_key: object) -> bool:
    """Проверить ключ игры по управляемому серверному каталогу."""
    return isinstance(game_key, str) and game_key in GAME_CATALOG


def game_name(game_key: str) -> str:
    """Вернуть отображаемое название игры по её стабильному ключу."""
    return GAME_CATALOG.get(game_key, game_key)
