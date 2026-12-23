"""What an owner reads must not name parts of the machinery."""
from pathlib import Path

from personal_assistant import trip_watch

SKILL = Path(__file__).parents[1] / "skills" / "trip-concierge" / "SKILL.md"


def test_the_trip_offer_is_the_same_plain_question_in_code_and_guide():
    source = Path(trip_watch.__file__).read_text()
    question = source.split('"question": "', 1)[1].split('"', 1)[0]
    assert f'"{question}"' in SKILL.read_text()
    assert question.endswith("?") and not {"wake", "watch?", "short-lived", "pulse"} & set(question.lower().split())
