"""
main-srv/tests/test_extraction.py

Unit tests for memory.semantic_memory.extraction (pure rules, no DB).
"""

from memory.semantic_memory.extraction import (
    parse_model_items,
    validate_quote,
    find_source_message,
    apply_source_rules,
    render_type_placeholders,
    normalize_subject_kind,
    derive_raw_candidate,
    filter_agent_delta,
    select_messages_within_budget,
    build_chunk_header,
    build_chunk_text,
    SUBJECT_KIND_TO_KNOWLEDGE_CLASS,
    CONFIDENCE_HIGH,
    CONFIDENCE_MEDIUM,
    CONFIDENCE_LOW,
)

OWNER_ACTOR_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
AGENT_ACTOR_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"

USER_MSG = {
    "id": "11111111-1111-1111-1111-111111111111",
    "actor_id": OWNER_ACTOR_ID,
    "actor_type": "owner",
    "row_text": "Я хочу выучить Python до конца года.",
}
ASSIST_MSG = {
    "id": "22222222-2222-2222-2222-222222222222",
    "actor_id": AGENT_ACTOR_ID,
    "actor_type": "system",
    "row_text": "Я Кая и всегда отвечаю от лица женского рода.",
}


def test_parse_model_items_plain_json():
    items = parse_model_items('{"items": [{"type": "goal", "content": "abc"}]}')
    assert items == [{"type": "goal", "content": "abc"}]


def test_parse_model_items_code_fence():
    raw = '```json\n{"items": [{"type": "fact", "content": "x"}]}\n```'
    items = parse_model_items(raw)
    assert items == [{"type": "fact", "content": "x"}]


def test_parse_model_items_invalid_returns_empty():
    assert parse_model_items("не json вовсе") == []
    assert parse_model_items("") == []


def test_validate_quote_found_with_whitespace():
    quote = "Я хочу   выучить Python"
    source, ok = validate_quote(quote, [USER_MSG])
    assert ok is True
    assert source["id"] == USER_MSG["id"]


def test_validate_quote_not_found():
    source, ok = validate_quote("этой фразы нет в сообщении", [USER_MSG, ASSIST_MSG])
    assert ok is False
    assert source is None


def test_find_source_message_prefers_user_on_duplicate():
    both = [
        {"id": "a", "actor_type": "system", "row_text": "повтор фразы"},
        {"id": "b", "actor_type": "owner", "row_text": "повтор фразы"},
    ]
    source = find_source_message("повтор фразы", both)
    assert source["id"] == "b"


def test_apply_source_rules_user_class_direct():
    assert apply_source_rules("user", True, "owner") == ("user", "fact", CONFIDENCE_HIGH)


def test_apply_source_rules_user_class_indirect():
    assert apply_source_rules("user", False, "user") == ("user", "hypothesis", CONFIDENCE_MEDIUM)


def test_apply_source_rules_agent_class_from_user():
    assert apply_source_rules("agent", True, "owner") == ("agent", "fact", CONFIDENCE_HIGH)


def test_apply_source_rules_world_class_from_user():
    assert apply_source_rules("world", True, "owner") == ("world", "fact", CONFIDENCE_MEDIUM)


def test_apply_source_rules_assistant_world_is_hypothesis():
    assert apply_source_rules("world", True, "system") == ("world", "hypothesis", CONFIDENCE_LOW)


def test_apply_source_rules_anti_echo_rejects_agent_from_assistant():
    assert apply_source_rules("agent", True, "system") is None


def test_apply_source_rules_assistant_user_class_rejected():
    assert apply_source_rules("user", True, "system") is None


def test_apply_source_rules_unknown_class_rejected():
    assert apply_source_rules("unknown", True, "owner") is None


def test_render_type_placeholders_from_dictionary():
    text = "type — строго одно из: {{type_list}}.\nТипы:\n{{types}}"
    types = [
        {"name": "fact", "description": "Устойчивое утверждение", "knowledge_class": "user"},
        {"name": "world_fact", "description": "Знание о мире", "knowledge_class": "world"},
    ]
    rendered = render_type_placeholders(text, types)
    assert "type — строго одно из: fact, world_fact." in rendered
    assert "- fact — Устойчивое утверждение" in rendered
    assert "- world_fact — Знание о мире" in rendered
    assert "{{" not in rendered


def test_render_type_placeholders_empty_dictionary():
    rendered = render_type_placeholders("{{type_list}}|{{types}}", [])
    assert rendered == "|"

def test_derive_raw_candidate_happy_path():
    item = {
        "content": "Хочет выучить Python до конца года.",
        "quote": "Я хочу выучить Python до конца года.",
        "subject": "user",
        "is_direct": True,
    }
    cand, reason = derive_raw_candidate(item, [USER_MSG], max_content_tokens=1000)
    assert cand is not None, reason
    assert "type_hint" not in cand
    assert "knowledge_class" not in cand
    assert "subject_mention" not in cand
    assert cand["subject_kind"] == "user"
    assert cand["user_id"] == OWNER_ACTOR_ID
    assert cand["messages_ids"] == [USER_MSG["id"]]
    assert cand["content_hash"]
    assert cand["source_actor_type"] == "owner"
    assert cand["is_direct"] is True


def test_derive_raw_candidate_assistant_source_kept_raw():
    assistant_msg = {
        "id": "33333333-3333-3333-3333-333333333333",
        "actor_id": AGENT_ACTOR_ID,
        "actor_type": "system",
        "row_text": "Столица Франции — Париж.",
    }
    item = {
        "content": "Столица Франции — Париж.",
        "quote": "Столица Франции — Париж.",
        "subject": "none",
        "is_direct": True,
    }
    cand, reason = derive_raw_candidate(item, [assistant_msg], max_content_tokens=1000)
    assert cand is not None, reason
    assert cand["source_actor_type"] == "system"
    # Автор реплики — агент: user_id заполняется его актором ещё на извлечении.
    assert cand["user_id"] == AGENT_ACTOR_ID
    assert cand["subject_kind"] == "none"


def test_derive_raw_candidate_unknown_subject_defaults_none():
    item = {
        "content": "Хочет выучить Python до конца года.",
        "quote": "Я хочу выучить Python до конца года.",
        "subject": "кто-то",
        "is_direct": True,
    }
    cand, reason = derive_raw_candidate(item, [USER_MSG], max_content_tokens=1000)
    assert cand is not None, reason
    assert cand["subject_kind"] == "none"


def test_normalize_subject_kind_closed_list():
    assert normalize_subject_kind("user") == "user"
    assert normalize_subject_kind(" AGENT ") == "agent"
    assert normalize_subject_kind("third_party") == "third_party"
    assert normalize_subject_kind(None) == "none"
    assert normalize_subject_kind("Ассистент") == "none"


def test_subject_kind_maps_to_knowledge_class():
    assert SUBJECT_KIND_TO_KNOWLEDGE_CLASS["user"] == "user"
    assert SUBJECT_KIND_TO_KNOWLEDGE_CLASS["agent"] == "agent"
    assert SUBJECT_KIND_TO_KNOWLEDGE_CLASS["third_party"] == "world"
    assert SUBJECT_KIND_TO_KNOWLEDGE_CLASS["none"] == "world"


def test_derive_raw_candidate_rejects_missing_quote():
    item = {"content": "x", "quote": "цитаты нет", "is_direct": True}
    cand, reason = derive_raw_candidate(item, [USER_MSG], max_content_tokens=1000)
    assert cand is None
    assert "quote" in reason


def test_select_messages_within_budget():
    messages = [
        {"id": "1", "row_text": "aaaa"},
        {"id": "2", "row_text": "bbbb"},
        {"id": "3", "row_text": "cccc"},
    ]
    selected = select_messages_within_budget(messages, 10, count_fn=len)
    assert [m["id"] for m in selected] == ["1", "2"]


def test_select_messages_oversized_first_is_taken_alone():
    messages = [{"id": "1", "row_text": "x" * 50}, {"id": "2", "row_text": "yy"}]
    selected = select_messages_within_budget(messages, 10, count_fn=len)
    assert [m["id"] for m in selected] == ["1"]


def test_build_chunk_header_and_text():
    header = build_chunk_header("Покупка ноутбука", ["Kaya", "Owner"])
    assert "Тема диалога: Покупка ноутбука" in header
    assert "Известные субъекты: Kaya, Owner" in header

    text = build_chunk_text(header, [USER_MSG, ASSIST_MSG])
    assert "[Пользователь]" in text
    assert "[Ассистент]" in text
    assert USER_MSG["row_text"] in text


def _cand(actor, h):
    return {"source_actor_type": actor, "content_hash": h}


def test_filter_agent_delta_keeps_user_and_new_agent():
    candidates = [_cand("owner", "h_user"), _cand("system", "h_new")]
    kept, dropped = filter_agent_delta(candidates, existing_hashes=set())
    assert [c["content_hash"] for c in kept] == ["h_user", "h_new"]
    assert dropped == 0


def test_filter_agent_delta_drops_agent_known_in_memory():
    candidates = [_cand("system", "h_known"), _cand("system", "h_new")]
    kept, dropped = filter_agent_delta(candidates, existing_hashes={"h_known"})
    assert [c["content_hash"] for c in kept] == ["h_new"]
    assert dropped == 1


def test_filter_agent_delta_drops_agent_inbatch_duplicate():
    candidates = [_cand("system", "h1"), _cand("system", "h1"), _cand("system", "h2")]
    kept, dropped = filter_agent_delta(candidates, existing_hashes=set())
    assert [c["content_hash"] for c in kept] == ["h1", "h2"]
    assert dropped == 1


def test_filter_agent_delta_never_drops_user_duplicates():
    candidates = [_cand("owner", "h1"), _cand("owner", "h1")]
    kept, dropped = filter_agent_delta(candidates, existing_hashes={"h1"})
    assert len(kept) == 2
    assert dropped == 0

