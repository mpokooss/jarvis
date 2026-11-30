import os
import tempfile
from typing import Any

import imageio_ffmpeg
import yt_dlp


def download_youtube_mp3(url: str) -> tuple[str, str, str]:
    """
    Κατεβάζει τον ήχο από ένα YouTube link και τον μετατρέπει σε MP3.
    Επιστρέφει: (mp3_path, title, temp_dir)
    """
    temp_dir = tempfile.mkdtemp(prefix="jarvis_yt_")
    ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()

    ydl_opts: Any = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(temp_dir, "%(title).80s.%(ext)s"),
        "ffmpeg_location": ffmpeg_path,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True) or {}
        title = str(info.get("title") or "YouTube Audio")

    for fname in os.listdir(temp_dir):
        if fname.endswith(".mp3"):
            return os.path.join(temp_dir, fname), title, temp_dir

    raise FileNotFoundError("Δεν δημιουργήθηκε αρχείο MP3.")