#!/usr/bin/env python3
"""Host-side STT laboratory for Kartonnen Madam.

This does not touch the production API.  It creates a fixed Dutch corpus,
turns it into WAV fixtures with the existing Google TTS client, applies
repeatable acoustic degradations with ffmpeg, sends the results to an STT
provider, and scores the transcripts.

Stages
------
  fixtures     Google TTS -> stt-lab/audio/<fixture>/base.wav
  simulate     ffmpeg -> stt-lab/audio/<fixture>/<profile>.wav
  transcribe   Groq / optional Google STT -> stt-lab/results/transcripts.jsonl
  score        WER/CER/exact/command/no-speech report

Examples
--------
  agent/.venv/bin/python tools/stt_lab.py fixtures --limit 3
  agent/.venv/bin/python tools/stt_lab.py simulate
  agent/.venv/bin/python tools/stt_lab.py transcribe \\
      --models whisper-large-v3-turbo,whisper-large-v3 \\
      --prompt "Kartonnen Madam. Commando's: status, pas, stop."
  agent/.venv/bin/python tools/stt_lab.py score

The generated ``stt-lab/`` tree is ignored by git.  Start with the host-only
``clean48``/``mono16``/``muffle``/``quiet`` variants; validate the best
candidate later through the Pi speaker and HAT microphones.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import wave
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "agent"
CORPUS_PATH = Path(__file__).with_name("stt_corpus.json")
DEFAULT_OUT = ROOT / "stt-lab"
DEFAULT_PROMPT = (
    "Kartonnen Madam. Commando's: status, pas, stop, help. "
    "Dieren: aap, beer, hond, poes, uil, zebra."
)
AUDIO_EXTS = (".wav",)


def load_dotenv(path: Path) -> None:
    """Load simple KEY=VALUE lines without overwriting the shell."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def setup_agent_env() -> None:
    load_dotenv(AGENT_DIR / ".env")
    credential = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
    local_credential = AGENT_DIR / "secrets" / "cloud_speech.json"
    if local_credential.is_file() and (
        not credential or not Path(credential).is_file()
    ):
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(local_credential)
    if str(AGENT_DIR) not in sys.path:
        sys.path.insert(0, str(AGENT_DIR))


def settings():
    setup_agent_env()
    from app.config import Settings

    return Settings.from_env()


def google_tts(voice: str | None = None):
    setup_agent_env()
    from app.providers.tts import GoogleTTS

    cfg = settings()
    if voice:
        language = "-".join(voice.split("-")[:2]) or cfg.tts_language
        cfg = replace(cfg, tts_voice=voice, tts_language=language)
    return GoogleTTS(cfg)


def run(cmd: list[str], *, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=capture, text=True)


def slug(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-") or "item"


def load_corpus(path: Path = CORPUS_PATH) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise SystemExit(f"corpus is empty or not a list: {path}")
    return data


def wav_info(path: Path) -> dict[str, Any]:
    with wave.open(str(path), "rb") as handle:
        return {
            "channels": handle.getnchannels(),
            "width": handle.getsampwidth(),
            "rate": handle.getframerate(),
            "frames": handle.getnframes(),
            "duration": handle.getnframes() / max(1, handle.getframerate()),
        }


def volumedetect(path: Path) -> dict[str, float | None]:
    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-i", str(path),
            "-af", "volumedetect", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
    )
    out = proc.stderr
    result: dict[str, float | None] = {"mean_db": None, "max_db": None}
    for line in out.splitlines():
        match = re.search(r"(mean|max)_volume:\s*(-?[\d.]+) dB", line)
        if match:
            result[f"{match.group(1)}_db"] = float(match.group(2))
    return result


def _parse_voices(value: str | None) -> list[str]:
    if not value:
        return [os.environ.get("TTS_VOICE", "nl-BE-Chirp3-HD-Achernar")]
    voices: list[str] = []
    for part in value.split(","):
        part = part.strip()
        if part:
            voices.append(part)
    return voices


def cmd_fixtures(args: argparse.Namespace) -> int:
    out = Path(args.out).resolve()
    audio_dir = out / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    corpus = load_corpus(Path(args.corpus))
    if args.limit:
        corpus = corpus[: args.limit]
    voices = _parse_voices(args.voice)
    entries: list[dict[str, Any]] = []
    generated = 0
    skipped = 0

    for voice in voices:
        tts = None
        for item in corpus:
            fixture_id = f"{item['id']}--{slug(voice)}"
            target = audio_dir / fixture_id / "base.wav"
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_file() and not args.force:
                skipped += 1
            elif item.get("kind") == "negative":
                mode = item.get("negative", "silence")
                if mode == "noise":
                    source = "anoisesrc=color=pink:amplitude=0.03:d=2.0"
                else:
                    source = "anullsrc=r=24000:cl=mono"
                run(
                    [
                        "ffmpeg", "-hide_banner", "-loglevel", "error",
                        "-y", "-f", "lavfi", "-i", source,
                        "-t", "2.0", "-ar", "24000", "-ac", "1",
                        "-c:a", "pcm_s16le", str(target),
                    ]
                )
                generated += 1
            else:
                if tts is None:
                    tts = google_tts(voice)
                audio = tts.synthesize(item["text"])
                target.write_bytes(audio)
                if wav_info(target)["duration"] <= 0:
                    raise SystemExit(f"TTS produced empty audio: {target}")
                generated += 1
            info = wav_info(target)
            entries.append(
                {
                    "fixture_id": fixture_id,
                    "id": item["id"],
                    "text": item.get("text", ""),
                    "expected": item.get("expected", item.get("text", "")),
                    "kind": item.get("kind", "phrase"),
                    "subject": item.get("subject"),
                    "voice": voice,
                    "base_file": str(target.relative_to(out)),
                    "duration_s": round(info["duration"], 3),
                }
            )

    manifest = {
        "corpus": str(Path(args.corpus).resolve()),
        "voices": voices,
        "items": entries,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"fixtures: {len(entries)} item(s), {generated} generated, "
        f"{skipped} reused -> {out / 'manifest.json'}"
    )
    return 0



PROFILES = ("clean48", "mono16", "muffle", "quiet", "noisy", "clip", "far")


def _simulate_one(src: Path, dst: Path, profile: str, duration: float) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    common = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(src),
    ]
    if profile == "clean48":
        cmd = common + ["-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(dst)]
    elif profile == "mono16":
        cmd = common + ["-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)]
    elif profile == "muffle":
        cmd = common + [
            "-af", "highpass=f=100,lowpass=f=3000,volume=-6dB",
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(dst),
        ]
    elif profile == "quiet":
        cmd = common + [
            "-af", "volume=-12dB",
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(dst),
        ]
    elif profile == "clip":
        cmd = common + [
            "-af", "volume=12dB",
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(dst),
        ]
    elif profile == "far":
        cmd = common + [
            "-af", "highpass=f=100,lowpass=f=4000,volume=-12dB,aecho=0.8:0.9:40:0.2",
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(dst),
        ]
    elif profile == "noisy":
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(src),
            "-f", "lavfi", "-t", f"{duration:.3f}",
            "-i", "anoisesrc=color=pink:amplitude=0.08",
            "-filter_complex",
            "[0:a]highpass=f=100,volume=-3dB[a];"
            "[1:a]volume=0.5[n];"
            "[a][n]amix=inputs=2:duration=first:normalize=0[out]",
            "-map", "[out]", "-ar", "48000", "-ac", "2",
            "-c:a", "pcm_s16le", str(dst),
        ]
    else:
        raise ValueError(f"unknown profile: {profile}")
    run(cmd)


def cmd_simulate(args: argparse.Namespace) -> int:
    out = Path(args.out).resolve()
    manifest_path = out / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(f"missing {manifest_path}; run fixtures first")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    unknown = set(profiles) - set(PROFILES)
    if unknown:
        raise SystemExit(f"unknown profile(s): {', '.join(sorted(unknown))}")
    count = 0
    for entry in manifest.get("items", []):
        if args.limit and count >= args.limit:
            break
        base = out / entry["base_file"]
        if not base.is_file():
            continue
        duration = float(entry.get("duration_s") or 1.0)
        variants = entry.setdefault("variants", {})
        for profile in profiles:
            dst = base.parent / f"{profile}.wav"
            if dst.is_file() and not args.force:
                pass
            else:
                _simulate_one(base, dst, profile, duration)
            stats = volumedetect(dst)
            variants[profile] = {
                "file": str(dst.relative_to(out)),
                "duration_s": round(wav_info(dst)["duration"], 3),
                "mean_db": stats["mean_db"],
                "max_db": stats["max_db"],
                "clipped": stats["max_db"] is not None and stats["max_db"] >= -0.1,
            }
        count += 1
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"simulate: {count} fixture(s), profiles={','.join(profiles)}")
    return 0



def _audio_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _groq_transcribe(
    path: Path, model: str, prompt: str, language: str, temperature: float
) -> str:
    setup_agent_env()
    import httpx

    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY is not set")
    base_url = os.environ.get(
        "STT_BASE_URL", "https://api.groq.com/openai/v1"
    ).rstrip("/")
    data = {
        "model": model,
        "language": (language or "nl").split("-")[0].lower(),
        "response_format": "json",
        "temperature": str(temperature),
    }
    if prompt:
        data["prompt"] = prompt[:2000]
    files = {"file": (path.name, path.read_bytes(), "audio/wav")}
    headers = {"Authorization": f"Bearer {key}"}
    last: Exception | None = None
    for attempt in (1, 2, 3, 4):
        try:
            with httpx.Client(timeout=60.0) as client:
                response = client.post(
                    f"{base_url}/audio/transcriptions",
                    headers=headers,
                    data=data,
                    files=files,
                )
            if response.status_code == 429:
                last = RuntimeError(
                    f"Groq HTTP 429: {response.text[:200]}"
                )
                if attempt < 4:
                    retry_after = response.headers.get("retry-after")
                    wait = float(retry_after) if retry_after else 5.0 * attempt
                    time.sleep(max(1.0, wait))
                    continue
            if response.status_code in {500, 502, 503, 504}:
                last = RuntimeError(
                    f"Groq HTTP {response.status_code}: "
                    f"{response.text[:200]}"
                )
                if attempt < 4:
                    time.sleep(2.0 * attempt)
                    continue
            if response.status_code >= 400:
                raise RuntimeError(
                    f"Groq HTTP {response.status_code}: {response.text[:200]}"
                )
            return str(response.json().get("text", "")).strip()
        except Exception as exc:  # noqa: BLE001 - lab records provider errors
            last = exc
            if attempt < 4:
                time.sleep(2.0 * attempt)
                continue
            break
    raise RuntimeError(f"Groq STT failed: {last}")


def _google_transcribe(
    path: Path, prompt: str, language: str, model: str = ""
) -> str:
    setup_agent_env()
    try:
        from google.cloud import speech
    except ImportError as exc:
        raise RuntimeError(
            "google-cloud-speech is not installed; "
            "install it in agent/.venv to use --provider google"
        ) from exc
    import tempfile

    temp_fd, temp_name = tempfile.mkstemp(suffix=".wav")
    os.close(temp_fd)
    temp_path: Path = Path(temp_name)
    # Google v1's synchronous recognizer silently returns no result for very
    # short words (e.g. "aap", "pas", "stop").  A short trailing pad makes
    # those utterances usable without changing the speech content.
    run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(path), "-af", "apad=pad_dur=1.0",
            "-ar", "16000", "-ac", "1",
            "-c:a", "pcm_s16le", str(temp_path),
        ]
    )
    source = temp_path
    try:
        client = speech.SpeechClient()
        config_kwargs: dict[str, Any] = {
            "encoding": speech.RecognitionConfig.AudioEncoding.LINEAR16,
            "sample_rate_hertz": 16000,
            "language_code": language or "nl-BE",
        }
        if model and model != "google-cloud-stt":
            config_kwargs["model"] = model
        config = speech.RecognitionConfig(**config_kwargs)
        if prompt:
            phrases = [
                p.strip()
                for p in re.split(r"[,;.\n]", prompt)
                if p.strip() and len(p.strip()) < 200
            ]
            if phrases:
                config.speech_contexts = [
                    speech.SpeechContext(phrases=phrases, boost=10.0)
                ]
        audio = speech.RecognitionAudio(content=source.read_bytes())
        response = client.recognize(config=config, audio=audio)
        return " ".join(
            result.alternatives[0].transcript.strip()
            for result in response.results
            if result.alternatives
        ).strip()
    finally:
        temp_path.unlink(missing_ok=True)



def _local_transcribe(path: Path, model: str, language: str) -> str:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "faster-whisper is not installed; install it to use --provider local"
        ) from exc
    recognizer = WhisperModel(model)
    segments, _info = recognizer.transcribe(
        str(path), language=(language or "nl").split("-")[0], vad_filter=True
    )
    return " ".join(segment.text.strip() for segment in segments).strip()


def _google_v2_transcribe(
    path: Path, prompt: str, language: str, model: str = ""
) -> str:
    setup_agent_env()
    try:
        from google.cloud import speech_v2
    except ImportError as exc:
        raise RuntimeError("google-cloud-speech v2 is not installed") from exc
    credential = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
    project = os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
    if not project and credential and Path(credential).is_file():
        try:
            project = json.loads(Path(credential).read_text()).get(
                "project_id", ""
            )
        except (OSError, ValueError):
            project = ""
    if not project:
        try:
            import google.auth

            _credentials, project = google.auth.default()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"cannot determine Google project: {exc}") from exc
    fd, temp_name = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(path), "-af", "apad=pad_dur=1.0",
                "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
                str(temp_path),
            ]
        )
        with wave.open(str(temp_path), "rb") as handle:
            frames = handle.readframes(handle.getnframes())
    finally:
        temp_path.unlink(missing_ok=True)
    client = speech_v2.SpeechClient()
    recognizer = f"projects/{project}/locations/global/recognizers/_"
    config = speech_v2.RecognitionConfig(
        explicit_decoding_config=speech_v2.ExplicitDecodingConfig(
            encoding=speech_v2.ExplicitDecodingConfig.AudioEncoding.LINEAR16,
            sample_rate_hertz=16000,
            audio_channel_count=1,
        ),
        language_codes=[language or "nl-BE"],
        model=model or "latest_short",
    )
    try:
        response = client.recognize(
            request=speech_v2.RecognizeRequest(
                recognizer=recognizer,
                config=config,
                content=frames,
            )
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Google STT v2 failed: {exc}") from exc
    return " ".join(
        result.alternatives[0].transcript.strip()
        for result in response.results
        if result.alternatives
    ).strip()


def _openai_transcribe(
    path: Path, model: str, prompt: str, language: str
) -> str:
    import httpx

    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        key_file = Path(
            os.environ.get(
                "OPENAI_API_KEY_FILE", "/home/vic/.config/madam/openai.key"
            )
        )
        try:
            key = key_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise RuntimeError(f"OpenAI key file unavailable: {exc}") from exc
    if not key:
        raise RuntimeError("OpenAI API key is empty")
    data = {
        "model": model or "gpt-4o-transcribe",
        "language": (language or "nl").split("-")[0].lower(),
        "response_format": "json",
    }
    if prompt:
        data["prompt"] = prompt[:2000]
    headers = {"Authorization": f"Bearer {key}"}
    files = {"file": (path.name, path.read_bytes(), "audio/wav")}
    last: Exception | None = None
    for attempt in (1, 2, 3):
        try:
            with httpx.Client(timeout=60.0) as client:
                response = client.post(
                    "https://api.openai.com/v1/audio/transcriptions",
                    headers=headers,
                    data=data,
                    files=files,
                )
            if response.status_code in {429, 500, 502, 503, 504}:
                last = RuntimeError(
                    f"OpenAI HTTP {response.status_code}: "
                    f"{response.text[:200]}"
                )
                if attempt < 3:
                    time.sleep(2.0 * attempt)
                    continue
            if response.status_code >= 400:
                raise RuntimeError(
                    f"OpenAI HTTP {response.status_code}: {response.text[:200]}"
                )
            return str(response.json().get("text", "")).strip()
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < 3:
                time.sleep(2.0 * attempt)
                continue
            break
    raise RuntimeError(f"OpenAI transcription failed: {last}")



def _transcribe_file(
    path: Path, provider: str, model: str, prompt: str,
    language: str, temperature: float,
) -> str:
    if provider == "groq":
        return _groq_transcribe(path, model, prompt, language, temperature)
    if provider == "google":
        return _google_transcribe(path, prompt, language, model)
    if provider == "google-v2":
        return _google_v2_transcribe(path, prompt, language, model)
    if provider == "openai":
        return _openai_transcribe(path, model, prompt, language)
    if provider == "local":
        return _local_transcribe(path, model, language)
    raise RuntimeError(f"unknown provider: {provider}")




def cmd_transcribe(args: argparse.Namespace) -> int:
    setup_agent_env()
    out = Path(args.out).resolve()
    manifest_path = out / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(f"missing {manifest_path}; run fixtures/simulate first")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    models = [
        model.strip()
        for model in (
            args.models or os.environ.get("STT_MODEL", "whisper-large-v3-turbo")
        ).split(",")
        if model.strip()
    ]
    prompt = ""
    if not args.no_prompt:
        if args.prompt_file:
            prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip()
        else:
            prompt = (args.prompt or DEFAULT_PROMPT).strip()
    prompt_name = args.prompt_name or ("none" if not prompt else "prompt")
    variants = [
        variant.strip()
        for variant in (
            args.variants
            or "clean48,mono16,muffle,quiet,noisy,far"
        ).split(",")
        if variant.strip()
    ]
    cache_dir = out / "results" / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    if args.interval is not None:
        interval = max(0.0, args.interval)
    elif args.provider == "groq":
        interval = 3.2  # Groq free tier: 20 RPM per model
    elif args.provider == "google":
        interval = 0.5
    else:
        interval = 0.0
    last_call = 0.0
    output = (
        Path(args.output) if args.output else out / "results" / "transcripts.jsonl"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    if not args.append:
        output.write_text("", encoding="utf-8")

    count = 0
    errors = 0
    with output.open("a", encoding="utf-8") as handle:
        for entry in manifest.get("items", []):
            if args.limit and count >= args.limit:
                break
            item_variants = entry.get("variants") or {}
            for variant in variants:
                variant_info = item_variants.get(variant)
                if not variant_info:
                    continue
                if args.fixture and args.fixture not in entry["fixture_id"]:
                    continue
                path = out / variant_info["file"]
                if not path.is_file():
                    continue
                sha = _audio_sha(path)
                for model in models:
                    count += 1
                    key = hashlib.sha256(
                        json.dumps(
                            {
                                "sha": sha,
                                "provider": args.provider,
                                "model": model,
                                "prompt": prompt,
                                "language": args.language,
                                "temperature": args.temperature,
                            },
                            sort_keys=True,
                        ).encode()
                    ).hexdigest()
                    cache_file = cache_dir / f"{key}.json"
                    if cache_file.is_file() and not args.no_cache:
                        result = json.loads(
                            cache_file.read_text(encoding="utf-8")
                        )
                        result["cached"] = True
                    else:
                        if interval and last_call:
                            wait = interval - (time.monotonic() - last_call)
                            if wait > 0:
                                time.sleep(wait)
                        started = time.monotonic()
                        error = ""
                        hypothesis = ""
                        try:
                            hypothesis = _transcribe_file(
                                path, args.provider, model, prompt,
                                args.language, args.temperature,
                            )
                        except Exception as exc:  # noqa: BLE001
                            error = str(exc)
                            errors += 1
                        last_call = time.monotonic()
                        result = {
                            "fixture_id": entry["fixture_id"],
                            "id": entry["id"],
                            "kind": entry["kind"],
                            "expected": entry.get("expected", ""),
                            "text": entry.get("text", ""),
                            "voice": entry.get("voice", ""),
                            "variant": variant,
                            "provider": args.provider,
                            "model": model,
                            "prompt_name": prompt_name,
                            "prompt": prompt,
                            "language": args.language,
                            "temperature": args.temperature,
                            "hypothesis": hypothesis,
                            "error": error,
                            "latency_s": round(time.monotonic() - started, 3),
                            "audio_sha256": sha,
                            "audio_file": str(path.relative_to(out)),
                            "mean_db": variant_info.get("mean_db"),
                            "max_db": variant_info.get("max_db"),
                            "clipped": variant_info.get("clipped", False),
                            "cached": False,
                        }
                        if not error:
                            cache_file.write_text(
                                json.dumps(result, ensure_ascii=False, indent=2),
                                encoding="utf-8",
                            )
                    handle.write(json.dumps(result, ensure_ascii=False) + "\n")
                    handle.flush()
    print(
        f"transcribe: {count} call(s), {errors} error(s), "
        f"provider={args.provider}, models={','.join(models)} -> {output}"
    )
    return 0


def normalize_text(value: str) -> str:
    """Normalize transcript/gold text for exact and edit-distance scoring."""
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def levenshtein(left: list[str], right: list[str]) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for i, left_item in enumerate(left, start=1):
        current = [i]
        for j, right_item in enumerate(right, start=1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[j] + 1,
                    previous[j - 1] + (left_item != right_item),
                )
            )
        previous = current
    return previous[-1]


def word_error_rate(expected: str, hypothesis: str) -> float:
    expected_words = normalize_text(expected).split()
    hypothesis_words = normalize_text(hypothesis).split()
    if not expected_words:
        return 0.0
    return levenshtein(expected_words, hypothesis_words) / len(expected_words)


def char_error_rate(expected: str, hypothesis: str) -> float:
    expected_chars = list(normalize_text(expected))
    hypothesis_chars = list(normalize_text(hypothesis))
    if not expected_chars:
        return 0.0
    return levenshtein(expected_chars, hypothesis_chars) / len(expected_chars)


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round((len(ordered) - 1) * fraction)))
    return ordered[index]


def _dedupe_results(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        key = (
            row.get("fixture_id"),
            row.get("variant"),
            row.get("provider"),
            row.get("model"),
            row.get("prompt_name"),
            row.get("language"),
            row.get("temperature"),
        )
        latest[key] = row
    return list(latest.values())



def cmd_score(args: argparse.Namespace) -> int:
    out = Path(args.out).resolve()
    input_path = (
        Path(args.input)
        if args.input
        else out / "results" / "transcripts.jsonl"
    )
    if not input_path.is_file():
        raise SystemExit(f"missing results file: {input_path}")
    rows: list[dict[str, Any]] = []
    for line in input_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    rows = _dedupe_results(rows)
    if not rows:
        raise SystemExit(f"no result rows in {input_path}")

    groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for row in rows:
        key = (
            str(row.get("provider", "")),
            str(row.get("model", "")),
            str(row.get("prompt_name", "")),
            str(row.get("variant", "")),
        )
        group = groups.setdefault(
            key,
            {
                "n": 0,
                "errors": 0,
                "exact_ok": 0,
                "exact_total": 0,
                "command_ok": 0,
                "command_total": 0,
                "word_ok": 0,
                "word_total": 0,
                "wer": [],
                "cer": [],
                "negative_total": 0,
                "negative_fp": 0,
                "latencies": [],
                "clipped": 0,
                "failures": [],
            },
        )
        group["n"] += 1
        if row.get("error"):
            group["errors"] += 1
            continue
        expected = str(row.get("expected", ""))
        hypothesis = str(row.get("hypothesis", ""))
        kind = str(row.get("kind", ""))
        exact = normalize_text(expected) == normalize_text(hypothesis)
        if kind == "negative":
            group["negative_total"] += 1
            if normalize_text(hypothesis):
                group["negative_fp"] += 1
                group["failures"].append(row)
        else:
            group["exact_total"] += 1
            group["exact_ok"] += int(exact)
            group["wer"].append(word_error_rate(expected, hypothesis))
            group["cer"].append(char_error_rate(expected, hypothesis))
            if kind == "command":
                group["command_total"] += 1
                group["command_ok"] += int(exact)
            elif kind == "word":
                group["word_total"] += 1
                group["word_ok"] += int(exact)
            if not exact:
                group["failures"].append(row)
        group["latencies"].append(float(row.get("latency_s") or 0.0))
        group["clipped"] += int(bool(row.get("clipped")))

    def rate(ok: int, total: int) -> str:
        return f"{100.0 * ok / total:.1f}% ({ok}/{total})" if total else "-"

    lines = [
        "| provider | model | prompt | variant | n | errors | exact | WER | CER | command | word | no-speech FP | clipped | p95 latency |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    summary_groups: list[dict[str, Any]] = []
    for key, group in sorted(groups.items()):
        provider, model, prompt_name, variant = key
        wer_mean = (
            sum(group["wer"]) / len(group["wer"]) if group["wer"] else 0.0
        )
        cer_mean = (
            sum(group["cer"]) / len(group["cer"]) if group["cer"] else 0.0
        )
        fp_text = (
            f"{group['negative_fp']}/{group['negative_total']}"
            if group["negative_total"]
            else "-"
        )
        lines.append(
            "| "
            + " | ".join(
                [
                    provider,
                    model,
                    prompt_name,
                    variant,
                    str(group["n"]),
                    str(group["errors"]),
                    rate(group["exact_ok"], group["exact_total"]),
                    f"{wer_mean:.3f}",
                    f"{cer_mean:.3f}",
                    rate(group["command_ok"], group["command_total"]),
                    rate(group["word_ok"], group["word_total"]),
                    fp_text,
                    str(group["clipped"]),
                    f"{percentile(group['latencies'], 0.95):.2f}s",
                ]
            )
            + " |"
        )

        summary_groups.append(
            {
                "provider": provider,
                "model": model,
                "prompt_name": prompt_name,
                "variant": variant,
                "n": group["n"],
                "errors": group["errors"],
                "exact": group["exact_ok"],
                "exact_total": group["exact_total"],
                "wer": round(wer_mean, 4),
                "cer": round(cer_mean, 4),
                "command": group["command_ok"],
                "command_total": group["command_total"],
                "word": group["word_ok"],
                "word_total": group["word_total"],
                "negative_fp": group["negative_fp"],
                "negative_total": group["negative_total"],
                "clipped": group["clipped"],
                "p95_latency_s": round(
                    percentile(group["latencies"], 0.95), 3
                ),
                "failures": [
                    {
                        "fixture_id": row.get("fixture_id"),
                        "expected": row.get("expected"),
                        "hypothesis": row.get("hypothesis"),
                        "error": row.get("error"),
                    }
                    for row in group["failures"][:50]
                ],
            }
        )

    report = "\n".join(lines)
    print(report)
    failures = [
        row for group in groups.values() for row in group["failures"]
    ]
    if failures and not args.no_failures:
        print("\nFailures:")
        for row in failures[: args.show_failures]:
            print(
                f"  {row.get('variant'):>8} {row.get('model'):>28} "
                f"{row.get('prompt_name', ''):>8} {row.get('fixture_id')}: "
                f"{row.get('expected')!r} -> {row.get('hypothesis')!r}"
            )
        if len(failures) > args.show_failures:
            print(f"  ... {len(failures) - args.show_failures} more")
    summary_path = out / "results" / "summary.json"
    summary_path.write_text(
        json.dumps(
            {"input": str(input_path), "groups": summary_groups},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    markdown_path = out / "results" / "summary.md"
    markdown_path.write_text(
        "# STT lab summary\n\n"
        f"Input: `{input_path}`\n\n"
        + report
        + "\n",
        encoding="utf-8",
    )
    print(f"\nsummary -> {summary_path} and {markdown_path}")
    return 0




def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Host-side STT lab for Kartonnen Madam (no production API)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    fixtures = sub.add_parser("fixtures", help="generate Google TTS fixtures")
    fixtures.add_argument("--out", default=str(DEFAULT_OUT))
    fixtures.add_argument("--corpus", default=str(CORPUS_PATH))
    fixtures.add_argument("--voice", help="voice or comma-separated voices")
    fixtures.add_argument("--limit", type=int, default=0)
    fixtures.add_argument("--force", action="store_true")

    simulate = sub.add_parser(
        "simulate", help="create ffmpeg acoustic variants from fixtures"
    )
    simulate.add_argument("--out", default=str(DEFAULT_OUT))
    simulate.add_argument("--profiles", default=",".join(PROFILES))
    simulate.add_argument("--limit", type=int, default=0)
    simulate.add_argument("--force", action="store_true")

    transcribe = sub.add_parser(
        "transcribe", help="send variants to an STT provider"
    )
    transcribe.add_argument("--out", default=str(DEFAULT_OUT))
    transcribe.add_argument(
        "--provider",
        choices=("groq", "google", "google-v2", "openai", "local"),
        default="groq",
    )
    transcribe.add_argument(
        "--models", default="", help="comma-separated model names"
    )
    transcribe.add_argument(
        "--variants", default="", help="comma-separated profiles"
    )
    transcribe.add_argument(
        "--language", default=os.environ.get("STT_LANGUAGE", "nl-BE")
    )
    transcribe.add_argument(
        "--prompt", default="", help="STT prompt/phrase hint text"
    )
    transcribe.add_argument("--prompt-file", default="")
    transcribe.add_argument("--prompt-name", default="")
    transcribe.add_argument("--no-prompt", action="store_true")
    transcribe.add_argument("--temperature", type=float, default=0.0)
    transcribe.add_argument("--output", default="")
    transcribe.add_argument("--append", action="store_true")
    transcribe.add_argument("--no-cache", action="store_true")
    transcribe.add_argument("--fixture", default="", help="substring filter on fixture_id")
    transcribe.add_argument(
        "--interval", type=float, default=None,
        help="seconds between provider calls; auto=3.2s Groq, 0.5s Google",
    )
    transcribe.add_argument("--limit", type=int, default=0)

    score = sub.add_parser("score", help="score transcripts")
    score.add_argument("--out", default=str(DEFAULT_OUT))
    score.add_argument("--input", default="")
    score.add_argument("--show-failures", type=int, default=20)
    score.add_argument("--no-failures", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "fixtures":
        return cmd_fixtures(args)
    if args.command == "simulate":
        return cmd_simulate(args)
    if args.command == "transcribe":
        return cmd_transcribe(args)
    if args.command == "score":
        return cmd_score(args)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
