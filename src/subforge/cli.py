"""Command line interface for SubForge."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from .srt import (
    Cue,
    clean_cues,
    clean_text,
    parse_srt,
    parse_vtt,
    scale_cues,
    shift_cues,
    split_cues,
    validate_cues,
    write_ass,
    write_srt,
    write_txt,
    write_vtt,
)


def _require_finite(value: float, name: str) -> None:
    # argparse accepts "nan" and "inf" as floats, and the limit checks
    # below only compare against 0, so a non-finite value sailed through:
    # --seconds inf crashed later in format_timestamp with a raw
    # OverflowError traceback, --min-duration nan poisoned a
    # zero-duration cue into a NaN end time, and --max-duration /
    # --max-cps nan silently disabled the rule they were meant to set.
    # Reject them up front with a usable message, like the other
    # bad-limit checks.
    if not math.isfinite(value):
        raise SystemExit(f"{name} must be a finite number")


def _decode_subtitle_bytes(data: bytes, path: Path) -> str:
    # Windows Notepad's default "Unicode" save is UTF-16LE with a BOM,
    # and such files used to be rejected as "not valid UTF-8" with a
    # GBK conversion hint that did not fit them at all. A leading BOM
    # names the encoding unambiguously (UTF-8, UTF-16 or UTF-32, the
    # 4-byte UTF-32 marks checked before the 2-byte UTF-16 ones they
    # start with), so decode by it; anything else is tried as UTF-8,
    # like before. A file whose BOM promises UTF-16/32 but is then
    # truncated still fails with a clear message naming that encoding.
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        encoding, label = "utf-32", "UTF-32"
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding, label = "utf-16", "UTF-16"
    else:
        encoding, label = "utf-8-sig", "UTF-8"
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        # A GBK/Windows-1252 encoded subtitle (still common for Chinese
        # subtitles) used to crash with a raw traceback instead of a
        # usable message, like the other unreadable-input cases.
        raise SystemExit(
            f"Error: input file is not valid {label}: {path} "
            "(convert it to UTF-8 first, e.g. with iconv -f GBK -t UTF-8)"
        ) from None


def _read_cues(path: Path) -> list[Cue]:
    suffix = path.suffix.lower()
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise SystemExit(f"Error: input file not found: {path}") from None
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise SystemExit(f"Error: cannot read input file {path}: {detail}") from None
    if suffix in {".ass", ".ssa"}:
        # .ssa is the older sibling of .ass: same family, also export-only
        # for now. Without this it fell through to the SRT parser and
        # silently produced zero cues, so a convert would quietly write
        # an empty output file instead of telling the user.
        # The check runs after the file is read but before it is decoded:
        # a missing .ass/.ssa file used to report "not supported" instead
        # of "not found", so a mistyped filename looked like a format
        # problem — and a GBK-encoded .ass (common for Chinese subtitles)
        # used to report "not valid UTF-8, convert it first", a dead end,
        # since the converted file only then reported "not supported".
        # The format is unsupported whatever its encoding, so say that.
        raise SystemExit("ASS/SSA input is not supported yet (ASS/SSA is an export-only format for now).")
    text = _decode_subtitle_bytes(data, path)
    if suffix == ".vtt":
        cues = parse_vtt(text)
    elif suffix == ".srt":
        cues = parse_srt(text)
    else:
        # Be forgiving for files shared without a helpful extension.
        cues = parse_srt(text)
        if not cues:
            cues = parse_vtt(text)
    if not cues:
        # A file with no parseable cues used to flow silently into the
        # writing commands, which then produced an empty output file and
        # reported success ("Converted 0 cues") — the same quiet failure
        # the .ssa guard already fixed for ASS input. A warning (not an
        # error: a genuinely empty subtitle file is valid) tells the
        # user the input is probably the wrong file or format, without
        # breaking scripts that handle empty files. It goes to stderr so
        # --json output on stdout stays machine-readable.
        print(
            f"Warning: no subtitle cues found in {path} "
            "(is this a subtitle file?)",
            file=sys.stderr,
        )
    return cues


def _require_subtitle_output(path: Path) -> None:
    if path.suffix.lower() not in {".srt", ".vtt", ".txt", ".ass"}:
        raise SystemExit("Output must end in .srt, .vtt, .txt, or .ass")


def _write_cues(path: Path, cues: list[Cue]) -> None:
    _require_subtitle_output(path)
    suffix = path.suffix.lower()
    if suffix == ".srt":
        content = write_srt(cues)
    elif suffix == ".vtt":
        content = write_vtt(cues)
    elif suffix == ".txt":
        content = write_txt(cues)
    else:
        content = write_ass(cues)
    try:
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        # Mirror the clear input-file errors: an unwritable output path
        # (missing parent directory, a directory, no permission) used to
        # surface as a raw traceback instead of a usable message.
        detail = exc.strerror or str(exc)
        raise SystemExit(f"Error: cannot write output file {path}: {detail}") from None


def _require_ffmpeg() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg was not found. Install ffmpeg first, then retry this command.")
    return ffmpeg


def cmd_convert(args: argparse.Namespace) -> int:
    cues = _read_cues(args.input)
    _write_cues(args.output, cues)
    print(f"Converted {len(cues)} cues -> {args.output}")
    return 0


def cmd_shift(args: argparse.Namespace) -> int:
    _require_finite(args.seconds, "seconds")
    try:
        cues = shift_cues(_read_cues(args.input), args.seconds)
    except ValueError as exc:
        # shift_cues rejects an offset that overflows the timings;
        # surface it as a clean CLI error instead of a raw traceback,
        # like the other bad-limit checks.
        raise SystemExit(str(exc)) from None
    _write_cues(args.output, cues)
    print(f"Shifted {len(cues)} cues by {args.seconds:+.3f}s -> {args.output}")
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    _require_finite(args.min_duration, "min-duration")
    if args.min_duration < 0:
        raise SystemExit("min-duration must not be negative")
    try:
        cues = clean_cues(
            _read_cues(args.input),
            fix_overlaps=not args.keep_overlaps,
            min_duration=args.min_duration,
        )
    except ValueError as exc:
        # clean_cues rejects a cue whose timings are not finite
        # numbers; surface it as a clean CLI error instead of a raw
        # traceback, like the other bad-limit checks.
        raise SystemExit(str(exc)) from None
    _write_cues(args.output, cues)
    print(f"Cleaned {len(cues)} cues -> {args.output}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    cues = _read_cues(args.input)
    if not cues:
        if args.json:
            # --json promises machine-readable output: "No cues found"
            # is not JSON, so a script parsing stdout would break on
            # exactly the empty files it most needs to handle.
            print(json.dumps({
                "cues": 0,
                "starts_at": None,
                "ends_at": None,
                "duration_seconds": 0.0,
                "average_chars_per_cue": 0.0,
            }, ensure_ascii=False, indent=2))
        else:
            print("No cues found")
        return 0
    # Count the visible dialogue, not the raw markup, like validate
    # and the TXT writer already do: "<i>Hi</i>" is 2 chars a viewer
    # reads, not 9, so the average used to be inflated by tags and
    # entities.
    total_chars = sum(
        len(clean_text(cue.text).replace("\n", "")) for cue in cues
    )
    # Use the full span, not the first cue: input cues are not guaranteed to
    # be in chronological order.
    starts_at = min(cue.start for cue in cues)
    ends_at = max(cue.end for cue in cues)
    data = {
        "cues": len(cues),
        "starts_at": round(starts_at, 3),
        "ends_at": round(ends_at, 3),
        # A file whose cues are all inverted (end before start) has
        # no positive span; report 0 instead of a negative duration.
        "duration_seconds": round(max(0.0, ends_at - starts_at), 3),
        "average_chars_per_cue": round(total_chars / len(cues), 2),
    }
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for key, value in data.items():
            print(f"{key}: {value}")
    return 0


def cmd_fps(args: argparse.Namespace) -> int:
    _require_finite(args.from_fps, "from-fps")
    _require_finite(args.to_fps, "to-fps")
    if args.from_fps <= 0 or args.to_fps <= 0:
        raise SystemExit("Frame rates must be positive numbers")
    factor = args.from_fps / args.to_fps
    if not math.isfinite(factor) or factor <= 0:
        # Two finite frame rates can still overflow their ratio
        # (1e308 / 1e-308 -> inf) or underflow it to zero (1e-308 /
        # 1e308); either way scale_cues raised a raw ValueError
        # traceback instead of a usable message, like the other
        # bad-limit checks already reject up front.
        raise SystemExit("frame rates produce a retiming factor that is not finite and positive")
    try:
        cues = scale_cues(_read_cues(args.input), factor)
    except ValueError as exc:
        # scale_cues rejects a factor that overflows the timings (a
        # finite factor can still do that on a long cue); surface it
        # as a clean CLI error instead of a raw traceback, like the
        # other bad-limit checks.
        raise SystemExit(str(exc)) from None
    _write_cues(args.output, cues)
    print(f"Retimed {len(cues)} cues from {args.from_fps} fps to {args.to_fps} fps (x{factor:.6f}) -> {args.output}")
    return 0


def cmd_split(args: argparse.Namespace) -> int:
    _require_finite(args.max_duration, "max-duration")
    if args.max_chars < 0 or args.max_duration < 0:
        # 0 disables a rule, so a negative limit can only be a typo
        # (e.g. --max-chars -42): without this it silently behaved
        # like "disabled" and split nothing, the same quiet failure
        # the other commands already reject up front.
        raise SystemExit("max-chars and max-duration must not be negative (0 disables that rule)")
    try:
        cues = split_cues(
            _read_cues(args.input),
            max_chars=args.max_chars,
            max_duration=args.max_duration,
        )
    except ValueError as exc:
        # split_cues rejects a max_duration too small to split a cue of
        # this length (the piece count overflows a float); surface that
        # as a clean CLI error instead of a raw traceback, like the
        # other bad-limit checks.
        raise SystemExit(str(exc)) from None
    _write_cues(args.output, cues)
    print(f"Split into {len(cues)} cues -> {args.output}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    _require_finite(args.max_cps, "max-cps")
    _require_finite(args.min_duration, "min-duration")
    _require_finite(args.max_duration, "max-duration")
    if args.max_chars_per_line <= 0:
        # A zero or negative limit would flag every line / every cue
        # (a --max-cps of -5 reported a 3.7 chars/s cue as too fast),
        # the same nonsense-limit class clean and split already reject
        # up front instead of reporting success on garbage.
        raise SystemExit("max-chars-per-line must be positive")
    if args.max_cps <= 0:
        raise SystemExit("max-cps must be positive")
    if args.min_duration < 0:
        raise SystemExit("min-duration must not be negative")
    if args.max_duration <= 0:
        raise SystemExit("max-duration must be positive")
    if args.min_duration > args.max_duration:
        # The pair passes each check on its own but no duration can
        # satisfy both: a 4s cue at --min-duration 5 --max-duration 3
        # was reported as too short and too long at the same time.
        raise SystemExit("min-duration must not exceed max-duration")
    cues = _read_cues(args.input)
    issues = validate_cues(
        cues,
        max_chars_per_line=args.max_chars_per_line,
        max_cps=args.max_cps,
        min_duration=args.min_duration,
        max_duration=args.max_duration,
    )
    if args.json:
        print(json.dumps({"cues": len(cues), "issues": issues}, ensure_ascii=False, indent=2))
    elif not issues:
        print(f"OK: {len(cues)} cues, no issues found")
    else:
        for issue in issues:
            print(f"cue {issue['cue']}: [{issue['level']}] {issue['kind']} - {issue['message']}")
        errors = sum(1 for i in issues if i["level"] == "error")
        print(f"{len(issues)} issue(s): {errors} error(s), {len(issues) - errors} warning(s)")
    has_error = any(i["level"] == "error" for i in issues)
    if has_error or (args.strict and issues):
        return 1
    return 0


def _require_input_file(path: Path) -> None:
    # The subtitle commands already report a mistyped input path this way
    # (see _read_cues); the media commands handed the bad path straight to
    # ffmpeg / the Whisper model instead, so a typo surfaced as ffmpeg's
    # full startup banner plus "Command failed with exit code 254" — or,
    # for transcribe, only after the model had been loaded.
    if not path.is_file():
        raise SystemExit(f"Error: input file not found: {path}")


def _require_writable_output(path: Path) -> None:
    # The subtitle commands already report an unwritable output path
    # this way (see _write_cues), but the media commands handed the
    # bad path straight to ffmpeg: an output directory typo dumped
    # ffmpeg's full startup banner and ended with a cryptic
    # "Command failed with exit code 234" — and for transcribe the
    # failure only came after the Whisper model had been loaded.
    # Check up front, before any slow work starts.
    if path.is_dir():
        raise SystemExit(f"Error: cannot write output file {path}: Is a directory")
    if not path.parent.is_dir():
        raise SystemExit(
            f"Error: cannot write output file {path}: "
            f"parent directory does not exist: {path.parent}"
        )


def _require_distinct_output(output: Path, *inputs: Path) -> None:
    # The subtitle commands read the whole input before writing, so
    # in-place editing (convert in.srt in.srt) is safe there. The
    # media commands cannot edit in place: an output path naming an
    # input file used to reach ffmpeg, which dumped its startup
    # banner and ended with a cryptic "Command failed with exit code
    # 234" (or, for transcribe, would only overwrite the input after
    # the model had run). Reject it up front, like the other bad-path
    # checks. Resolved paths are compared so "./subs.srt" and a
    # symlinked spelling still count as the same file; samefile
    # covers hardlinks when the output already exists.
    for inp in inputs:
        same = output.resolve() == inp.resolve()
        if not same and output.exists() and inp.exists():
            same = output.samefile(inp)
        if same:
            raise SystemExit(
                f"Error: output file {output} is the same file as "
                f"input file {inp}; choose a different output path"
            )


def cmd_extract_audio(args: argparse.Namespace) -> int:
    _require_input_file(args.input)
    _require_distinct_output(args.output, args.input)
    _require_writable_output(args.output)
    ffmpeg = _require_ffmpeg()
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(args.input),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        str(args.output),
    ]
    subprocess.run(cmd, check=True)
    print(f"Extracted audio -> {args.output}")
    return 0


def cmd_burn(args: argparse.Namespace) -> int:
    subtitles = args.subtitles
    if not subtitles.is_file():
        raise SystemExit(f"Error: subtitle file not found: {subtitles}")
    if subtitles.suffix.lower() not in {".srt", ".vtt", ".ass", ".ssa"}:
        # ffmpeg's subtitles filter (libass) cannot read a plain-text or
        # otherwise unsupported subtitle file: without this it failed
        # inside ffmpeg with the full startup banner and a cryptic
        # "Command failed with exit code 183" instead of a usable
        # message — the same class of quiet failure the missing-file
        # checks already fix for burn's other inputs.
        raise SystemExit(
            "Error: burn needs a subtitle file ffmpeg can read "
            f"(.srt, .vtt, .ass, or .ssa), not {subtitles}"
        )
    _require_input_file(args.input)
    _require_distinct_output(args.output, args.input, subtitles)
    _require_writable_output(args.output)
    ffmpeg = _require_ffmpeg()
    # Stage the subtitles under a safe temporary name instead of embedding
    # the user's path in the filter graph: ffmpeg's filter parser mangles
    # quotes and colons in filenames (a path like "it's: tricky.srt" used
    # to fail, and no single backslash-escaping recipe covers the quote /
    # colon / backslash combinations). The staged copy keeps the original
    # suffix so the subtitles filter still detects the format, and is
    # removed afterwards whether ffmpeg succeeds or not.
    with tempfile.NamedTemporaryFile(
        suffix=subtitles.suffix, prefix="subforge-burn-", delete=False
    ) as tmp:
        staged = Path(tmp.name)
    try:
        shutil.copyfile(subtitles, staged)
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(args.input),
            "-vf",
            f"subtitles='{staged}'",
            "-c:a",
            "copy",
            str(args.output),
        ]
        subprocess.run(cmd, check=True)
    finally:
        staged.unlink(missing_ok=True)
    print(f"Burned subtitles -> {args.output}")
    return 0


def cmd_transcribe(args: argparse.Namespace) -> int:
    _require_input_file(args.input)
    _require_distinct_output(args.output, args.input)
    _require_writable_output(args.output)
    # The output format used to be checked only in _write_cues, after
    # the model had been loaded and the audio transcribed: a typo'd
    # extension (out.xyz) cost a full transcription run before failing
    # with "Output must end in ...". Reject it up front, before the
    # faster-whisper import, like the other bad-path checks.
    _require_subtitle_output(args.output)
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise SystemExit(
            "faster-whisper is not installed. Install the optional extra: "
            "pip install 'subforge[whisper]'"
        )

    model = WhisperModel(args.model, device="auto", compute_type="auto")
    segments, _info = model.transcribe(
        str(args.input),
        language=args.language or None,
        vad_filter=True,
    )
    cues = [
        Cue(start=float(seg.start), end=float(seg.end), text=seg.text.strip())
        for seg in segments
        if seg.text.strip()
    ]
    _write_cues(args.output, cues)
    print(f"Transcribed {len(cues)} cues -> {args.output}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="subforge", description="Video subtitle toolkit")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("convert", help="Convert between SRT, VTT and TXT; export ASS (write-only)")
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("shift", help="Shift all subtitle timings by seconds")
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--seconds", type=float, required=True, help="Example: 1.5 or -0.75")
    p.set_defaults(func=cmd_shift)

    p = sub.add_parser("clean", help="Remove tags, empty cues and repair overlaps")
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--keep-overlaps", action="store_true")
    p.add_argument("--min-duration", type=float, default=0.4)
    p.set_defaults(func=cmd_clean)

    p = sub.add_parser("info", help="Show basic statistics for a subtitle file")
    p.add_argument("input", type=Path)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("fps", help="Retime subtitles between frame rates (e.g. 25 -> 23.976)")
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--from-fps", type=float, required=True)
    p.add_argument("--to-fps", type=float, required=True)
    p.set_defaults(func=cmd_fps)

    p = sub.add_parser("split", help="Split over-long cues into shorter ones")
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--max-chars", type=int, default=42, help="0 disables the character rule")
    p.add_argument("--max-duration", type=float, default=5.0, help="Seconds; 0 disables the duration rule")
    p.set_defaults(func=cmd_split)

    p = sub.add_parser("validate", help="Check subtitles for overlaps, ordering, timing and readability problems")
    p.add_argument("input", type=Path)
    p.add_argument("--max-chars-per-line", type=int, default=42)
    p.add_argument("--max-cps", type=float, default=21.0, help="Max reading speed in chars/second")
    p.add_argument("--min-duration", type=float, default=0.3, help="Seconds; cues shorter than this are flagged too short")
    p.add_argument("--max-duration", type=float, default=7.0, help="Seconds; cues longer than this are flagged too long")
    p.add_argument("--strict", action="store_true", help="Exit non-zero on warnings too")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("extract-audio", help="Extract 16kHz mono audio with ffmpeg")
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.set_defaults(func=cmd_extract_audio)

    p = sub.add_parser("burn", help="Burn subtitles into a video with ffmpeg")
    p.add_argument("input", type=Path, help="Input video")
    p.add_argument("subtitles", type=Path, help="SRT/VTT/ASS/SSA subtitle file")
    p.add_argument("output", type=Path, help="Output video")
    p.set_defaults(func=cmd_burn)

    p = sub.add_parser("transcribe", help="Transcribe audio/video to subtitles with faster-whisper")
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--model", default="small", help="Whisper model size, e.g. tiny, base, small, medium")
    p.add_argument("--language", default="", help="Language code such as zh or en; empty = auto-detect")
    p.set_defaults(func=cmd_transcribe)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except subprocess.CalledProcessError as exc:
        print(f"Command failed with exit code {exc.returncode}", file=sys.stderr)
        return exc.returncode or 1


if __name__ == "__main__":
    raise SystemExit(main())
