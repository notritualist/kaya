"""
main-srv/tests/test_console_notices.py

Unit tests for services.console_notices (notice text and owner gating, no DB).
"""

from services.console_notices import (
    build_semantic_notice,
    notify_owner,
    enable_owner_console,
    disable_owner_console,
    is_owner_console_enabled,
)


def test_build_semantic_notice_contains_dialogue_and_flag():
    text = build_semantic_notice("e32f7dad-d5dd-4ffa-822e-0379b67b7496", 13)
    assert "13 candidate(s)" in text
    assert "e32f7dad-d5dd-4ffa-822e-0379b67b7496" in text
    assert "semantic_memory.sm_row.is_actual = true" in text
    assert "vectorized and deduplicated" in text


def test_notify_owner_silent_when_disabled(capsys):
    disable_owner_console()
    assert is_owner_console_enabled() is False
    notify_owner("hidden message")
    captured = capsys.readouterr()
    assert captured.out == ""


def test_notify_owner_prints_when_enabled(capsys):
    enable_owner_console()
    try:
        assert is_owner_console_enabled() is True
        notify_owner("owner message")
    finally:
        disable_owner_console()
    captured = capsys.readouterr()
    assert "owner message" in captured.out
