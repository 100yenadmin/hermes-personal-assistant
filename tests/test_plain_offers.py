"""What an owner reads must not name parts of the machinery."""
import re
from pathlib import Path

from personal_assistant import trip_watch

SKILL = Path(__file__).parents[1] / "skills" / "trip-concierge" / "SKILL.md"


def test_the_trip_offer_is_the_same_plain_question_in_code_and_guide():
    source = Path(trip_watch.__file__).read_text()
    question = source.split('"question": "', 1)[1].split('"', 1)[0]
    assert f'"{question}"' in SKILL.read_text()
    assert question.endswith("?") and not re.search(r"wake|pulse|probe|short-lived|a [a-z/-]* ?watch\b", question.lower())


def test_a_yes_to_the_offer_arms_everything_it_named():
    source = Path(trip_watch.__file__).read_text()
    then = source.split('"then": "', 1)[1].split('"', 1)[0]
    assert all(moment in then for moment in trip_watch.MOMENTS)
