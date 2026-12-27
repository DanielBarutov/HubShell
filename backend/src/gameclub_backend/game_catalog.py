"""Известные игры, время запуска которых подтверждается на сервере."""

from __future__ import annotations

import re
import uuid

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

GAME_PROCESS_NAMES: frozenset[str] = frozenset(
    {
        "cs2.exe",
        "dota2.exe",
        "VALORANT-Win64-Shipping.exe",
        "League of Legends.exe",
        "GTA5.exe",
        "r5apex.exe",
        "TslGame.exe",
        "Wow.exe",
    }
)

CUSTOM_GAME_KEY_PREFIX = "custom-"
_CUSTOM_GAME_KEY_RE = re.compile(r"^custom-[0-9a-f]{16}$")


def is_known_game(game_key: object) -> bool:
    """Проверить ключ игры по управляемому серверному каталогу."""
    return isinstance(game_key, str) and game_key in GAME_CATALOG


def is_custom_game_key(value: object) -> bool:
    """Проверить синтаксис ключа добавленного оператором процесса."""
    return isinstance(value, str) and _CUSTOM_GAME_KEY_RE.fullmatch(value) is not None


def new_custom_game_key() -> str:
    return f"{CUSTOM_GAME_KEY_PREFIX}{uuid.uuid4().hex[:16]}"


def game_name(game_key: str) -> str:
    """Вернуть отображаемое название игры по её стабильному ключу."""
    return GAME_CATALOG.get(game_key, game_key)
