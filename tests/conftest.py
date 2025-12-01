import shutil
import subprocess
from pathlib import Path

import pymupdf
import pytest


@pytest.fixture
def pdf_factory(tmp_path):
    def make(pages: list[str], name: str = "paper.pdf") -> Path:
        path = tmp_path / name
        with pymupdf.open() as doc:
            for text in pages:
                page = doc.new_page()
                result = page.insert_textbox(pymupdf.Rect(50, 50, 540, 790), text, fontsize=11)
                assert result >= 0, "Fixture text overflowed its page."
            doc.save(path)
        return path

    return make


@pytest.fixture
def research_pdf(pdf_factory):
    return pdf_factory(
        [
            "A Synthetic Irrigation Study\nAbstract\n"
            "This fictional study compares two irrigation schedules "
            "using a small illustrative dataset. "
            "The dataset is synthetic and is not evidence about real farms.\n"
            "1. Introduction\n"
            "Water availability motivates comparison of fixed "
            "and sensor-based irrigation schedules. "
            "This paper describes a controlled illustration rather than a field trial.",
            "2. Methods\n"
            "The authors simulated twelve plots for thirty days "
            "and kept the soil assumptions constant. "
            "Six synthetic plots used a fixed schedule and six used sensor-based watering.\n"
            "3. Results\n"
            "The simulated sensor group consumed eighteen percent less water "
            "in this illustrative setup. "
            "The result applies only to the assumptions used by the simulation.\n"
            "4. Limitations\n"
            "The study did not include field measurements or different climate conditions. "
            "The authors caution against extrapolating the synthetic results "
            "to operational farms.\n"
            "5. References\n"
            "EXCLUDED CITATION MATERIAL SHOULD NEVER ENTER THE TRANSCRIPT.",
        ]
    )


@pytest.fixture(scope="session")
def tone_mp3(tmp_path_factory):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Install FFmpeg for the media integration checks.")
    path = tmp_path_factory.mktemp("media") / "tone.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.25:sample_rate=44100",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(path),
        ],
        check=True,
    )
    return path
