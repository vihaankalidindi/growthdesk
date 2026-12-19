"""Package the complete shipping source and guides without local runtime data."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text().strip()
NAME = f"growthdesk-{VERSION}"
DEST = ROOT / "dist" / f"{NAME}.zip"
EXCLUDED = {".venv", "__pycache__", ".pytest_cache", ".env", "config.json", ".DS_Store"}
FILES = [ROOT / name for name in (".gitignore", "Package.swift", "README.md", "Research.md",
                                  "Fidelity.md", "Launch GrowthDesk.command", "VERSION")]
for folder in (".github", "Assets", "Sources", "Scripts", "backend", "advisor", "docs"):
    FILES.extend(path for path in (ROOT / folder).rglob("*")
                 if path.is_file() and not path.is_symlink() and not EXCLUDED.intersection(path.parts)
                 and path.suffix not in {".pyc", ".sqlite", ".sqlite-wal", ".sqlite-shm", ".pem", ".key"})
DEST.parent.mkdir(parents=True, exist_ok=True)
with ZipFile(DEST, "w", compression=ZIP_DEFLATED) as archive:
    for path in sorted(FILES):
        archive.write(path, Path(NAME) / path.relative_to(ROOT))
print(DEST)
