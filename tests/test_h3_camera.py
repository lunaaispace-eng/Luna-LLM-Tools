"""Check the examples the writers use to plan H3 cuts, without calling a model."""
import importlib.util
from pathlib import Path
import re

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("h3_validate", ROOT / "h3_validate.py")
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


@pytest.mark.parametrize("route", ["T2V", "I2V", "Ref2VA", "Ref2VA_Song"])
def test_full_body_has_room_for_motion(route):
    preset = (ROOT / "prompts" / f"MinimaxH3_{route}_Architect.md").read_text(encoding="utf-8")
    rules, examples = preset.lower().split("## examples", 1)
    assert "medium wide, full body" not in preset.lower()
    assert "full-body long shot" in rules
    assert "three quarters of the frame height" in rules
    assert "headroom" in rules and "below both feet" in rules
    assert "before describing" in rules and "highest" in rules and "widest" in rules
    assert "full-body long shot" in examples
    if route == "I2V":
        assert "keyframes take priority" in rules
    elif route == "Ref2VA_Song":
        assert "keep the requested full-body" in rules


@pytest.mark.parametrize("route", ["T2V", "I2V", "Ref2VA", "Ref2VA_Song"])
def test_three_shot_example(route):
    preset = (ROOT / "prompts" / f"MinimaxH3_{route}_Architect.md").read_text(encoding="utf-8")
    examples = re.findall(r"```text\n(.*?)\n```", preset, re.S)
    sequences = [s for s in examples if "\n[Shot 3] At " in s]
    assert sequences, "Show how two cuts make three distinct shots"
    assert "Cuts: automatic" in preset
    assert "Cut times:" in preset
    assert not re.search(r"At \d\d:\d\d\.\d{3}, (?:live-action|cinematic)", preset, re.I)
    for sequence in sequences:
        assert validator.validate_h3(sequence)[1] == []
        shots = re.findall(r"^\[Shot (\d+)\] (.*)", sequence, re.M)
        assert [n for n, _ in shots] == ["1", "2", "3"]
        assert "At 00:" not in shots[0][1]
        for _, body in shots[1:]:
            assert re.match(r"At 00:\d\d\.\d{3}, the camera cuts to ", body)
        if route.startswith("Ref"):
            assert "Live-action" in sequence.split("detailed_description:")[1].split("[Shot 1]")[0]
            assert "<Subject 3>" not in sequence  # one person, one location
        else:
            assert shots[0][1].startswith("Live-action")
        if route == "I2V":
            assert sequence.startswith("For the target video, at 0.00 seconds")
        if route.endswith("Song"):
            assert "<Audio 1>: fully_copy" in sequence
            assert not re.search(r"<d>|\b(?:beat|bpm|lips|jaw|mouth)\b", sequence, re.I)
