"""Reject development labels in text shipped with the app."""
from pathlib import Path
import re
import sys

pattern = re.compile(r"\b(?:alpha|beta|todo|coming soon|placeholder)\b", re.IGNORECASE)
root = Path(__file__).resolve().parents[1]
app = Path(sys.argv[1])
files = [root / "README.md", root / "advisor/README.md", root / "Fidelity.md", root / "Research.md"]
files += list((app / "Contents/Resources/docs").rglob("*.md"))
files += list((root / "Sources/GrowthDeskV2").glob("*.swift"))
files += list((root / "advisor/growthdesk_advisor").glob("*.html"))
for path in files:
    if path.name.lower() == "changelog.md":
        continue
    for num, line in enumerate(path.read_text().splitlines(), 1):
        # An HTML input hint is a real field label, rather than a development marker.
        if path.suffix == ".html":
            line = re.sub(r'placeholder="[^"]*"|::placeholder', '', line)
        if pattern.search(line):
            raise SystemExit(f"Development label in {path}:{num}")
print("No development labels in shipped interface or documentation")
