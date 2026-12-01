"""Create a source archive of the active app, backend, reports, tests and guides."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "dist/GrowthDesk-source.zip"
FILES = [ROOT / item for item in (
    ".gitignore", "Package.swift", "README.md", "Research.md", "Fidelity.md",
    "Launch GrowthDesk.command", "Scripts/build-macos.sh",
    "Scripts/build-release-macos.sh", "Scripts/service_entry.py",
    "Scripts/smoke-packaged-service.py", "Scripts/package-source.py",
    ".github/workflows/macos.yml",
)]
for folder in ("backend/growthdesk", "backend/reports", "backend/tests",
               "Sources/GrowthDeskV2", "Sources/MacOnly", "docs"):
    FILES.extend(path for path in (ROOT / folder).rglob("*") if path.is_file()
                 and "__pycache__" not in path.parts and path.suffix != ".pyc")
DEST.parent.mkdir(parents=True, exist_ok=True)
with ZipFile(DEST, "w", compression=ZIP_DEFLATED) as archive:
    for path in sorted(FILES):
        archive.write(path, path.relative_to(ROOT))
print(DEST)
