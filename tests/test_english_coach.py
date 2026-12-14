"""During a pending quiz, a new English word must be saved, not graded as a wrong answer."""
import time

from openowl.agents.english_coach import agent


def pending(word, minutes_ago=5, mid=42):
    return f"{word}\ten2th\t{time.time() - minutes_ago * 60}\t{mid}"


def test_unrelated_english_word_is_a_new_word():
    assert not agent.is_answer(pending("resilient"), {"text": "leverage"})


def test_misspelt_attempt_is_an_answer():
    assert agent.is_answer(pending("resilient"), {"text": "resilent"})


def test_thai_text_is_an_answer():
    assert agent.is_answer(pending("resilient"), {"text": "ยืดหยุ่น"})


def test_reply_to_the_quiz_is_always_an_answer():
    assert agent.is_answer(pending("resilient", minutes_ago=120), {"text": "leverage", "reply_to_message": {"message_id": 42}})


def test_after_15_minutes_everything_is_a_new_word():
    assert not agent.is_answer(pending("resilient", minutes_ago=20), {"text": "resilent"})
