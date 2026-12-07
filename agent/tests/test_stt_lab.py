import importlib.util
import json
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_lab():
    path = ROOT / "tools" / "stt_lab.py"
    spec = importlib.util.spec_from_file_location("stt_lab", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


lab = load_lab()


def make_wav(path: Path, rate=16000, seconds=0.2):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))


def test_normalization_and_edit_distance():
    assert lab.normalize_text("  Status,  ") == "status"
    assert lab.normalize_text("Ik zeg áap!") == "ik zeg aap"
    assert lab.levenshtein(list("aap"), list("op")) == 2
    assert lab.word_error_rate("ik zeg aap", "ik zeg op") == pytest.approx(1 / 3)


def test_simulate_profiles_are_real_audio(tmp_path):
    source = tmp_path / "base.wav"
    make_wav(source, rate=24000, seconds=0.4)
    for profile in ("clean48", "mono16", "muffle", "quiet", "noisy", "clip", "far"):
        target = tmp_path / f"{profile}.wav"
        lab._simulate_one(source, target, profile, 0.4)
        info = lab.wav_info(target)
        assert info["frames"] > 0
        if profile == "mono16":
            assert info["rate"] == 16000
            assert info["channels"] == 1
        else:
            assert info["rate"] == 48000


def test_score_reports_exact_and_no_speech_false_positive(tmp_path):
    out = tmp_path / "lab"
    results = out / "results"
    results.mkdir(parents=True)
    rows = [
        {
            "fixture_id": "status",
            "variant": "clean48",
            "provider": "groq",
            "model": "test-model",
            "prompt_name": "none",
            "expected": "status",
            "hypothesis": "Status,",
            "kind": "command",
            "latency_s": 0.2,
        },
        {
            "fixture_id": "neg",
            "variant": "clean48",
            "provider": "groq",
            "model": "test-model",
            "prompt_name": "none",
            "expected": "",
            "hypothesis": "aap",
            "kind": "negative",
            "latency_s": 0.2,
        },
    ]
    input_path = results / "transcripts.jsonl"
    input_path.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
    )
    args = lab.build_parser().parse_args(
        ["score", "--out", str(out), "--input", str(input_path), "--no-failures"]
    )
    assert lab.cmd_score(args) == 0
    summary = json.loads((results / "summary.json").read_text(encoding="utf-8"))
    group = summary["groups"][0]
    assert group["exact"] == 1
    assert group["exact_total"] == 1
    assert group["negative_fp"] == 1
    assert (results / "summary.md").is_file()
