import pytest

from app.media import has_audio, ladder_for, probe_height, transcode


@pytest.mark.parametrize(
    ("height", "expected"),
    [
        (240, ["360p"]),
        (360, ["360p"]),
        (480, ["360p"]),
        (719, ["360p"]),
        (720, ["360p", "720p"]),
        (1080, ["360p", "720p"]),
    ],
)
def test_ladder_follows_the_source_height(height, expected):
    assert ladder_for(height) == expected


@pytest.mark.parametrize(
    ("clip", "qualities", "audio"),
    [("1080", ["360p", "720p"], True), ("480", ["360p"], True), ("720-silent", ["360p", "720p"], False)],
)
def test_transcode_writes_the_ladder_and_removes_the_source(clips, tmp_path, clip, qualities, audio):
    source = tmp_path / "abc.upload"
    source.write_bytes(clips[clip].read_bytes())
    assert has_audio(source) is audio

    assert transcode(source, tmp_path, "abc") == qualities

    assert not source.exists()
    assert not (tmp_path / "abc.hls.part").exists()
    folder = tmp_path / "abc"
    assert (folder / "master.m3u8").read_text().count("#EXT-X-STREAM-INF") == len(qualities)
    for quality in qualities:
        assert (folder / quality / "seg_000.ts").is_file()
        playlist = folder / quality / "index.m3u8"
        assert probe_height(playlist) == int(quality[:-1])
        assert has_audio(playlist) is audio


def test_segments_are_aligned_between_qualities(clips, tmp_path):
    source = tmp_path / "abc.upload"
    source.write_bytes(clips["1080"].read_bytes())
    transcode(source, tmp_path, "abc")
    durations = [
        [line for line in (tmp_path / "abc" / q / "index.m3u8").read_text().splitlines() if line.startswith("#EXTINF")]
        for q in ("360p", "720p")
    ]
    assert durations[0] == durations[1]
    assert len(durations[0]) == 2  # 8 s coupées à 6 s


def test_failed_transcode_removes_its_partial_folder(clips, tmp_path, monkeypatch):
    source = tmp_path / "abc.upload"
    source.write_bytes(clips["480"].read_bytes())

    def failing(_source, part, _qualities):
        (part / "360p").mkdir()
        raise RuntimeError("ffmpeg")

    monkeypatch.setitem(transcode.__globals__, "build_ladder", failing)  # app.* est rechargé par les autres tests
    with pytest.raises(RuntimeError):
        transcode(source, tmp_path, "abc")
    assert not (tmp_path / "abc.hls.part").exists()
    assert source.exists()
