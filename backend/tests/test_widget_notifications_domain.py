import uuid

import pytest

from _widget_notification_helpers import NOW, QR_PREFIX, notification
from gameclub_backend.modules.widget_notifications.domain import from_stored

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"enabled": 1}, id="enabled_int"),
        pytest.param({"enabled": "true"}, id="enabled_str"),
        pytest.param({"audience_clients": 1}, id="clients_int"),
        pytest.param({"audience_guests": None}, id="guests_none"),
        pytest.param({"audience_clients": False, "audience_guests": False}, id="audience_none"),
        pytest.param({"duration_seconds": 0}, id="duration_zero"),
        pytest.param({"duration_seconds": 86401}, id="duration_above_max"),
        pytest.param({"duration_seconds": True}, id="duration_bool"),
        pytest.param({"duration_seconds": 20.0}, id="duration_float"),
        pytest.param({"duration_seconds": "20"}, id="duration_str"),
        pytest.param({"text": ""}, id="text_empty"),
        pytest.param({"text": "  \t  "}, id="text_spaces"),
        pytest.param({"text": "x" * 513}, id="text_513"),
        pytest.param({"text": "a\r\nb"}, id="text_crlf"),
        pytest.param({"text": "a\tb"}, id="text_tab"),
        pytest.param({"text": "a\x00b"}, id="text_control"),
        pytest.param({"qr_url": "ftp://example.com"}, id="qr_ftp"),
        pytest.param({"qr_url": "https://"}, id="qr_no_host"),
        pytest.param({"qr_url": "/promo"}, id="qr_relative"),
        pytest.param({"qr_url": "https://example.com/a b"}, id="qr_space"),
        pytest.param({"qr_url": "https://example.com/a\tb"}, id="qr_tab"),
        pytest.param({"qr_url": "https://example.com/a\x00b"}, id="qr_control"),
        pytest.param({"qr_url": QR_PREFIX + "a" * 1005}, id="qr_1025_chars"),
        pytest.param({"qr_url": QR_PREFIX + "ё" * 503}, id="qr_utf8_over_1024_bytes"),
        pytest.param({"revision": 0}, id="revision_zero"),
        pytest.param({"created_at": NOW.replace(tzinfo=None)}, id="created_at_naive"),
    ],
)
def test_domain_rejects_invalid_notification_fields(changes: dict[str, object]) -> None:
    """Проверяет, что домен отклоняет невалидные типы, границы и управляющие символы."""
    with pytest.raises(ValueError):
        notification(**changes)


@pytest.mark.parametrize(
    "changes,expected_text,expected_qr",
    [
        pytest.param({"text": "a" * 511}, "a" * 511, QR_PREFIX + "promo", id="text_511"),
        pytest.param({"text": "a" * 512}, "a" * 512, QR_PREFIX + "promo", id="text_512"),
        pytest.param(
            {"text": "  Первая\nвторая  "},
            "Первая\nвторая",
            QR_PREFIX + "promo",
            id="text_newline_and_trim",
        ),
        pytest.param(
            {"qr_url": "  https://example.com/qr  "},
            "Новое уведомление",
            "https://example.com/qr",
            id="qr_trim",
        ),
        pytest.param({"qr_url": ""}, "Новое уведомление", "", id="qr_empty"),
        pytest.param(
            {"qr_url": QR_PREFIX + "a" * 1004},
            "Новое уведомление",
            QR_PREFIX + "a" * 1004,
            id="qr_1024_chars",
        ),
        pytest.param(
            {"qr_url": QR_PREFIX + "ё" * 502},
            "Новое уведомление",
            QR_PREFIX + "ё" * 502,
            id="qr_1024_utf8_bytes",
        ),
        pytest.param(
            {"duration_seconds": 1}, "Новое уведомление", QR_PREFIX + "promo", id="duration_min"
        ),
        pytest.param(
            {"duration_seconds": 86400}, "Новое уведомление", QR_PREFIX + "promo", id="duration_max"
        ),
        pytest.param(
            {"audience_clients": False, "audience_guests": True},
            "Новое уведомление",
            QR_PREFIX + "promo",
            id="guests_only_with_qr",
        ),
        pytest.param(
            {"enabled": False},
            "Новое уведомление",
            QR_PREFIX + "promo",
            id="disabled_requires_text",
        ),
    ],
)
def test_domain_accepts_valid_boundaries_and_trims(
    changes: dict[str, object], expected_text: str, expected_qr: str
) -> None:
    """Проверяет допустимые границы полей, обрезку по краям и разрешённый перевод строки."""
    item = notification(**changes)
    assert item.text == expected_text
    assert item.qr_url == expected_qr


def test_from_stored_resets_invalid_legacy_qr_url() -> None:
    """Проверяет, что невалидная сохранённая ссылка сбрасывается в пустую без потери записи."""
    item = from_stored(
        id=uuid.uuid4(),
        enabled=True,
        audience_clients=True,
        audience_guests=False,
        duration_seconds=20,
        text="  Сохранённый текст  ",
        qr_url="   javascript:alert(1)   ",
        revision=3,
        created_at=NOW,
        updated_at=NOW,
    )
    assert item.qr_url == ""
    assert item.text == "Сохранённый текст"
    assert item.revision == 3
