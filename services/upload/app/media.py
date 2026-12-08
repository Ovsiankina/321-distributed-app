import os
import shutil
import subprocess
from pathlib import Path

from .config import transcode_timeout_seconds

FFMPEG_TIMEOUT_SECONDS = 30
SEGMENT_SECONDS = 6
# qualité -> (hauteur, débit vidéo en kb/s) ; l'ordre est celui de la plus basse à la plus haute.
RENDITIONS = {"360p": (360, 800), "720p": (720, 2500)}


def _probe(path: Path, *args: str) -> str | None:
    cmd = ["ffprobe", "-v", "error", *args, "-of", "default=noprint_wrappers=1:nokey=1", str(path)]
    try:
        completed = subprocess.run(
            cmd, check=True, capture_output=True, text=True, timeout=FFMPEG_TIMEOUT_SECONDS
        )
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    # ffprobe 5.1 (Debian) répète le flux d'une playlist HLS : on garde la première ligne.
    return completed.stdout.strip().partition("\n")[0]


def probe_duration(path: Path) -> int | None:
    try:
        seconds = int(float(_probe(path, "-show_entries", "format=duration") or ""))
    except ValueError:
        return None
    return seconds if seconds >= 1 else None


def probe_height(path: Path) -> int | None:
    """Hauteur du premier flux vidéo, None sans piste vidéo."""
    try:
        return int(_probe(path, "-select_streams", "v:0", "-show_entries", "stream=height") or "")
    except ValueError:
        return None


def has_audio(path: Path) -> bool:
    return bool(_probe(path, "-select_streams", "a:0", "-show_entries", "stream=codec_type"))


def ladder_for(height: int) -> list[str]:
    """360p toujours (une source plus petite est agrandie), 720p seulement si la source l'atteint."""
    return [q for q, (h, _kbps) in RENDITIONS.items() if q == "360p" or height >= h]


def build_ladder(source: Path, directory: Path, qualities: list[str]) -> None:
    """Un seul ffmpeg écrit master.m3u8, {q}/index.m3u8 et {q}/seg_NNN.ts dans directory."""
    audio = has_audio(source)
    count = len(qualities)
    scales = "".join(f"[s{i}]scale=-2:{RENDITIONS[q][0]}[v{i}];" for i, q in enumerate(qualities))
    split = f"[0:v]split={count}" + "".join(f"[s{i}]" for i in range(count)) + ";"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(source.resolve())]
    cmd += ["-filter_complex", split + scales.rstrip(";")]
    streams = []
    for i, q in enumerate(qualities):
        kbps = RENDITIONS[q][1]
        cmd += ["-map", f"[v{i}]"] + (["-map", "0:a:0"] if audio else [])
        cmd += [f"-maxrate:v:{i}", f"{kbps}k", f"-bufsize:v:{i}", f"{kbps * 2}k"]
        streams.append(f"v:{i}," + (f"a:{i}," if audio else "") + f"name:{q}")
        (directory / q).mkdir(parents=True, exist_ok=True)
    cmd += [
        "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "main", "-pix_fmt", "yuv420p",
        # Qualité constante plafonnée : une source légère reste légère, une source lourde est ramenée au plafond.
        "-crf", "23",
        # Images clés toutes les 6 s et nulle part ailleurs : les segments tombent aux mêmes instants dans toutes les qualités.
        "-sc_threshold", "0", "-x264-params", "keyint=infinite",
        "-force_key_frames", f"expr:gte(t,n_forced*{SEGMENT_SECONDS})",
        "-threads", "2",
    ]
    cmd += ["-c:a", "aac", "-b:a", "128k"] if audio else []
    cmd += [
        "-f", "hls", "-hls_time", str(SEGMENT_SECONDS), "-hls_playlist_type", "vod",
        "-hls_flags", "independent_segments", "-hls_segment_filename", "%v/seg_%03d.ts",
        "-master_pl_name", "master.m3u8", "-var_stream_map", " ".join(streams), "%v/index.m3u8",
    ]
    subprocess.run(cmd, cwd=directory, check=True, capture_output=True, timeout=transcode_timeout_seconds())


def qualities_in(folder: Path) -> list[str]:
    return [q for q in RENDITIONS if (folder / q / "index.m3u8").is_file()]


def transcode(source: Path, directory: Path, video_id: str) -> list[str]:
    """source -> {video_id}/ (écrit dans .hls.part puis renommé), source supprimée. Lève si ffmpeg échoue."""
    height = probe_height(source)
    if height is None:
        raise ValueError(f"{source.name} n'a pas de piste vidéo lisible")
    part = directory / f"{video_id}.hls.part"
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir()
    try:
        build_ladder(source, part, ladder_for(height))
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    os.replace(part, directory / video_id)
    source.unlink()
    return qualities_in(directory / video_id)


def make_thumbnail(path: Path) -> bytes | None:
    for offset in ("30", "1"):
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            offset,
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-vf",
            "scale=480:-2",
            "-q:v",
            "3",
            "-f",
            "image2pipe",
            "-c:v",
            "mjpeg",
            "-",
        ]
        try:
            completed = subprocess.run(
                cmd,
                check=True,
                capture_output=True,
                timeout=FFMPEG_TIMEOUT_SECONDS,
            )
        except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            continue
        if completed.stdout.startswith(b"\xff\xd8"):
            return completed.stdout
    return None
