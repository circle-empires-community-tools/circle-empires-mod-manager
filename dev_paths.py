"""Keep development-only temporary files in an isolated repository subtree."""
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent / ".build" / "tests"


def temporary_directory(*args, **kwargs):
    ROOT.mkdir(parents=True, exist_ok=True)
    return TemporaryDirectory(*args, dir=ROOT, **kwargs)
