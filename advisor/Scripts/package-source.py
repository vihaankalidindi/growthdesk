"""Create the standalone advisor source download without private runtime data."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
VERSION = (ROOT / "advisor/VERSION").read_text().strip()
DEST = ROOT / f"dist/GrowthDesk-Advisor-{VERSION}-source.zip"
FILES = [ROOT / "Start GrowthDesk Advisor.command", ROOT / "Assets/AppIcon.png"]
FILES.extend(path for path in (ROOT / "advisor").rglob("*")
             if path.is_file() and ".venv" not in path.parts and "__pycache__" not in path.parts
             and path.suffix not in {".pyc", ".sqlite"} and path.name not in {".env", "config.json"})
DEST.parent.mkdir(parents=True, exist_ok=True)
with ZipFile(DEST, "w", ZIP_DEFLATED) as archive:
    for path in sorted(FILES):
        archive.write(path, "GrowthDesk-Advisor/" + str(path.relative_to(ROOT)))
print(DEST)
