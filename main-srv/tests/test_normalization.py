"""
main-srv/tests/test_normalization.py

Unit tests for memory.semantic_memory.normalization (pure decision logic, no DB).
"""

from memory.semantic_memory.hashing import content_hash
from memory.semantic_memory.normalization import (
    plan_normalization,
    ACTION_NOOP,
    ACTION_NEW_VERSION,
    ACTION_REJECTED,
)


def test_plan_normalization_noop_when_unchanged():
    """Тот же content -> noop (новая версия не создаётся)."""
    original = "Пользователь хочет выучить Python к 2027 году."
    plan = plan_normalization(original, content_hash(original), original)
    assert plan["action"] == ACTION_NOOP
    assert plan["content"] == original


def test_plan_normalization_new_version_when_changed():
    """Пунктуация исправлена, числа/имена/отрицания сохранены -> новая версия."""
    original = "пользователь хочет выучить python к 2027 году"
    normalized = "Пользователь хочет выучить Python к 2027 году."
    plan = plan_normalization(original, content_hash(original), normalized)
    assert plan["action"] == ACTION_NEW_VERSION
    assert plan["content"] == normalized
    assert plan["content_hash"] == content_hash(normalized)


def test_plan_normalization_rejected_on_number_change():
    """Гард: изменение числа отбрасывает результат нормализации."""
    original = "Пользователь хочет выучить Python к 2027 году."
    normalized = "Пользователь хочет выучить Python к 2028 году."
    plan = plan_normalization(original, content_hash(original), normalized)
    assert plan["action"] == ACTION_REJECTED
    assert plan["content"] == original


def test_plan_normalization_rejected_on_empty():
    original = "Пользователь хочет выучить Python."
    plan = plan_normalization(original, content_hash(original), "")
    assert plan["action"] == ACTION_REJECTED
    assert plan["reason"]


def test_plan_normalization_rejected_on_negation_change():
    original = "Пользователь не хочет менять работу."
    normalized = "Пользователь хочет менять работу."
    plan = plan_normalization(original, content_hash(original), normalized)
    assert plan["action"] == ACTION_REJECTED
