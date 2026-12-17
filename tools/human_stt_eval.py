#!/usr/bin/env python3
"""Score a human acoustic capture against the fixed corpus.

Run on the workstation after ``acoustic_capture.py``:
  agent/.venv/bin/python tools/human_stt_eval.py \\
      --dir stt-human/baseline --provider google
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "agent")]

import stt_lab  # noqa: E402
from app.audio import normalize_peak_wav  # noqa: E402

DEFAULT_PROMPT = (
    "Kartonnen Madam. Commando's: status, pas, stop, help. "
    "Dieren: aap, beer, hond, poes, uil, zebra."
)


def transcribe(path: Path, provider: str, model: str, prompt: str, language: str):
    if provider == "google":
        return stt_lab._google_transcribe(path, prompt, language)
    if provider == "google-v2":
        return stt_lab._google_v2_transcribe(path, prompt, language, model)
    if provider == "openai":
        return stt_lab._openai_transcribe(path, model, prompt, language)
    return stt_lab._groq_transcribe(
        path, model or "whisper-large-v3", prompt, language, 0.0
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", required=True)
    parser.add_argument(
        "--provider",
        choices=("google", "google-v2", "openai", "groq"),
        default="google",
    )
    parser.add_argument("--model", default="")
    parser.add_argument("--language", default="nl-BE")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--no-prompt", action="store_true")
    parser.add_argument("--no-normalize", action="store_true")
    args = parser.parse_args()
    if not args.model:
        args.model = {
            "google": "google-v1",
            "google-v2": "latest_short",
            "openai": "gpt-4o-transcribe",
            "groq": "whisper-large-v3",
        }[args.provider]
    out = Path(args.dir).resolve()
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    prompt = "" if args.no_prompt else args.prompt
    results = []
    failures = []
    for item in manifest["items"]:
        path = out / item["file"]
        audio = path.read_bytes()
        if not args.no_normalize:
            audio = normalize_peak_wav(audio)
            temp = out / f".normalized_{item['file']}"
            temp.write_bytes(audio)
            score_path = temp
        else:
            score_path = path
        error = ""
        hypothesis = ""
        try:
            hypothesis = transcribe(
                score_path, args.provider, args.model, prompt, args.language
            )
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
        if score_path != path:
            score_path.unlink(missing_ok=True)
        expected = item.get("expected", "")
        kind = item.get("kind", "")
        exact = stt_lab.normalize_text(expected) == stt_lab.normalize_text(hypothesis)
        row = {
            **item,
            "provider": args.provider,
            "model": args.model,
            "hypothesis": hypothesis,
            "error": error,
            "exact": exact,
            "wer": stt_lab.word_error_rate(expected, hypothesis),
            "cer": stt_lab.char_error_rate(expected, hypothesis),
            "peak": stt_lab.volumedetect(path),
        }
        results.append(row)
        if kind == "negative":
            if stt_lab.normalize_text(hypothesis):
                failures.append(row)
        elif not exact or error:
            failures.append(row)
        print(
            f"{item['index']:02d} {kind:8} {expected!r:20} -> "
            f"{hypothesis!r:25} {'OK' if exact else 'FAIL'} "
            f"peak={row['peak'].get('max_db')} dB error={error[:80]}"
        )

    scored = [r for r in results if r["kind"] != "negative" and not r["error"]]
    commands = [r for r in scored if r["kind"] == "command"]
    words = [r for r in scored if r["kind"] == "word"]
    negatives = [r for r in results if r["kind"] == "negative"]
    summary = {
        "condition": manifest.get("condition"),
        "provider": args.provider,
        "model": args.model,
        "n": len(results),
        "scored": len(scored),
        "exact": sum(1 for r in scored if r["exact"]),
        "command": [sum(1 for r in commands if r["exact"]), len(commands)],
        "word": [sum(1 for r in words if r["exact"]), len(words)],
        "negative_fp": sum(
            1 for r in negatives if stt_lab.normalize_text(r["hypothesis"])
        ),
        "negative_total": len(negatives),
        "failures": failures,
    }
    (out / "results.json").write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("\nsummary:", json.dumps(summary, ensure_ascii=False))
    print(f"wrote {out / 'results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
