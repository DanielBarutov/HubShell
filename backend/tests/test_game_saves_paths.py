import pytest

from gameclub_backend.modules.game_saves.domain import GameSavesSettings, validate_local_path

pytestmark = pytest.mark.api

ROOT_BYPASS_PATHS = [
    r"C:\Games\..",
    "C:\\Games\\..\\",
    r"C:/Games/..",
    r"D:\Games\..\..",
    "/tmp/..",
    "/tmp/../",
    r"/tmp/a/../../..",
    r"\\nas\share\folder\..",
    "\\\\nas\\share\\folder\\..\\",
    "//nas/share/folder/..",
    r"\\nas\share\..",
    r"\\nas\share\folder\..\..",
    "\\\\nas\\share\\",
    "//nas/share/",
    r"\\nas",
    "C:\\",
    "C:/",
    "/",
    r"\\nas\share",
    "//nas/share",
]


@pytest.mark.parametrize("path", ROOT_BYPASS_PATHS)
def test_normalized_drive_fs_and_unc_roots_rejected(path):
    """Проверяет, что пути с .. и завершающими слешами, сводящиеся к корню, отклоняются."""
    with pytest.raises(ValueError):
        validate_local_path(path)
    with pytest.raises(ValueError):
        GameSavesSettings(True, "GTA6", path, ("GTA6.exe",))


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Games\Saves",
        "C:/Games/Saves",
        "/tmp/saves",
        r"\\nas\share\folder",
        r"C:\Games\..\Saves",
        "/tmp/../saves",
        r"\\nas\share\folder\..\saves",
    ],
)
def test_absolute_paths_below_root_accepted(path):
    """Проверяет, что допустимые абсолютные пути и .. внутри пути проходят валидацию."""
    validate_local_path(path)
    settings = GameSavesSettings(True, "GTA6", path, ("GTA6.exe",))
    assert settings.local_path == path
    assert settings.smb_folder == "GTA6"
    assert settings.process_names == ("GTA6.exe",)


@pytest.mark.parametrize(
    "path",
    ["relative/saves", r"C:saves", "C:\x00Games", "x" * 513],
)
def test_printable_length_and_absolute_checks_preserved(path):
    """Проверяет, что существующие проверки длины, непечатных символов и абсолютности работают."""
    with pytest.raises(ValueError):
        validate_local_path(path)


@pytest.mark.parametrize(
    "path",
    [
        r"\\?\UNC\nas\share",
        "\\\\?\\C:\\",
        r"\\?\C:\Games",
        "\\\\.\\C:\\",
        "//?/C:/",
        "//./C:/",
    ],
)
def test_windows_extended_and_device_paths_rejected(path):
    """Проверяет, что расширенные и device-префиксы Windows не принимаются за UNC."""
    with pytest.raises(ValueError):
        validate_local_path(path)
    with pytest.raises(ValueError):
        GameSavesSettings(True, "GTA6", path, ("GTA6.exe",))


@pytest.mark.parametrize("path", [r"\\nas\share\folder", r"C:\Games\Saves", "/tmp/saves"])
def test_ordinary_unc_drive_and_posix_paths_accepted(path):
    """Проверяет, что обычные UNC, дисковые и POSIX-пути по-прежнему принимаются."""
    validate_local_path(path)
    assert GameSavesSettings(True, "GTA6", path, ("GTA6.exe",)).local_path == path
