import shutil
import subprocess
from pathlib import Path

import pytest

from core.compositor.concatenator import VideoConcatenator
from models.task import SubtitleStyle


def _make_inputs(tmp_path: Path) -> list[str]:
    paths = [tmp_path / "scene-1.mp4", tmp_path / "scene-2.mp4"]
    for path in paths:
        path.write_bytes(b"input")
    return [str(path) for path in paths]


def test_concat_videos_uses_stream_copy_and_cleans_manifest(
    tmp_path: Path, monkeypatch,
) -> None:
    inputs = _make_inputs(tmp_path)
    output = tmp_path / "final.mp4"
    calls = []
    manifests = []

    def fake_run(cmd: list, desc: str = "") -> None:
        calls.append((cmd, desc))
        manifest = Path(cmd[cmd.index("-i") + 1])
        manifests.append(manifest.read_text(encoding="utf-8"))
        Path(cmd[-1]).write_bytes(b"output")

    monkeypatch.setattr(VideoConcatenator, "_run_ffmpeg", fake_run)

    result = VideoConcatenator.concat_videos(inputs, str(output))

    assert result == str(output)
    assert len(calls) == 1
    assert calls[0][1] == "stream-copy concat"
    assert calls[0][0][calls[0][0].index("-c") + 1] == "copy"
    assert "scene-1.mp4" in manifests[0]
    assert "scene-2.mp4" in manifests[0]
    assert not Path(f"{output}.concat.txt").exists()


def test_concat_videos_falls_back_to_single_thread_encoder(
    tmp_path: Path, monkeypatch,
) -> None:
    inputs = _make_inputs(tmp_path)
    output = tmp_path / "final.mp4"
    calls = []

    def fake_run(cmd: list, desc: str = "") -> None:
        calls.append((cmd, desc))
        if len(calls) == 1:
            Path(cmd[-1]).write_bytes(b"partial")
            raise RuntimeError("incompatible streams")
        Path(cmd[-1]).write_bytes(b"output")

    monkeypatch.setattr(VideoConcatenator, "_run_ffmpeg", fake_run)

    VideoConcatenator.concat_videos(inputs, str(output))

    assert [desc for _, desc in calls] == [
        "stream-copy concat",
        "low-memory concat",
    ]
    fallback_cmd = calls[1][0]
    assert fallback_cmd[fallback_cmd.index("-c:v") + 1] == "libx264"
    assert fallback_cmd[fallback_cmd.index("-threads") + 1] == "1"
    assert not Path(f"{output}.concat.txt").exists()


def test_write_ass_subtitles_preserves_vietnamese_and_style(tmp_path: Path) -> None:
    srt_path = tmp_path / "captions.srt"
    ass_path = tmp_path / "captions.ass"
    srt_path.write_text(
        "1\n00:00:00,000 --> 00:00:02,500\n"
        "Loa Bluetooth am thanh manh me\n\n",
        encoding="utf-8",
    )
    style = SubtitleStyle(
        fontsize=42,
        color="#00ffff",
        position=("center", "bottom-80"),
    )

    count = VideoConcatenator._write_ass_subtitles(
        str(srt_path), str(ass_path), style, 768, 1152, video_duration=5,
    )

    content = ass_path.read_text(encoding="utf-8")
    assert count == 1
    assert "PlayResX: 768" in content
    assert "Dialogue: 0,0:00:00.00,0:00:02.50" in content
    assert "Loa Bluetooth am thanh manh me" in content
    assert r"\pos(384,1072)" in content
    assert r"\c&H00FFFF00" in content


def test_ffmpeg_filter_path_escapes_windows_drive_and_spaces() -> None:
    escaped = VideoConcatenator._escape_filter_path(
        r"C:\video files\captions.ass"
    )

    assert r"C\:/video files/captions.ass" in escaped


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is unavailable")
def test_audio_subtitle_composition_runs_entirely_in_ffmpeg(tmp_path: Path) -> None:
    scene = tmp_path / "scene.mp4"
    audio = tmp_path / "voice.mp3"
    captions = tmp_path / "captions.srt"
    output = tmp_path / "final.mp4"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=360x640:d=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(scene),
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-c:a", "libmp3lame", str(audio),
        ],
        check=True,
    )
    captions.write_text(
        "1\n00:00:00,000 --> 00:00:01,800\n"
        "Video san pham dang duoc xu ly\n\n",
        encoding="utf-8",
    )

    result = VideoConcatenator.concat_videos_with_audio_overlay(
        [str(scene)],
        str(audio),
        str(captions),
        str(output),
        SubtitleStyle(fontsize=28),
    )

    assert result == str(output)
    assert output.stat().st_size > 0
    assert 1.8 <= VideoConcatenator._get_duration(str(output)) <= 2.1

