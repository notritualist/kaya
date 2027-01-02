"""
main-srv/tests/test_hashing.py

Unit tests for memory.semantic_memory.hashing (content hash + normalization guard).
Runs without a database.
"""

from memory.semantic_memory.hashing import content_hash, validate_normalization


def test_content_hash_ignores_extra_whitespace():
    """Лишние пробелы/переносы не должны менять хеш."""
    a = "Пользователь хочет выучить Python."
    b = "  Пользователь   хочет\nвыучить Python.  "
    assert content_hash(a) == content_hash(b)


def test_content_hash_sensitive_to_punctuation():
    """Изменение пунктуации меняет хеш (это должна ловить версионность)."""
    a = "Пользователь хочет выучить Python."
    b = "Пользователь хочет выучить Python!"
    assert content_hash(a) != content_hash(b)


def test_validate_normalization_identical_ok():
    text = "Пользователь хочет выучить Python к 2027 году."
    ok, reason = validate_normalization(text, text)
    assert ok is True
    assert reason == ""


def test_validate_normalization_punctuation_only_ok():
    original = "пользователь хочет выучить python к 2027 году"
    normalized = "Пользователь хочет выучить Python к 2027 году."
    ok, reason = validate_normalization(original, normalized)
    assert ok is True, reason


def test_validate_normalization_rejects_number_change():
    original = "Пользователь хочет выучить Python к 2027 году."
    normalized = "Пользователь хочет выучить Python к 2028 году."
    ok, reason = validate_normalization(original, normalized)
    assert ok is False
    assert "numbers" in reason


def test_validate_normalization_rejects_negation_change():
    original = "Пользователь не хочет менять работу."
    normalized = "Пользователь хочет менять работу."
    ok, reason = validate_normalization(original, normalized)
    assert ok is False
    assert "negation" in reason


def test_validate_normalization_rejects_name_change():
    original = "Пользователь работает с проектом Kaya каждый день."
    normalized = "Пользователь работает с проектом Кая каждый день."
    ok, reason = validate_normalization(original, normalized)
    assert ok is False
    assert "names" in reason


def test_validate_normalization_rejects_empty():
    ok, reason = validate_normalization("некоторый текст", "   ")
    assert ok is False
    assert reason
