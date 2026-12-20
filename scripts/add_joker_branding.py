#!/usr/bin/env python3
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import json, re, os

archive = Path("Joker.zip")
source = Path("branding/joker-logo.svg")
if not archive.is_file() or not source.is_file():
    raise SystemExit("Joker.zip or branding/joker-logo.svg is missing")

logo = source.read_bytes()
tmp = archive.with_suffix(".branded.zip")
with ZipFile(archive, "r") as zin, ZipFile(tmp, "w", ZIP_DEFLATED) as zout:
    names = zin.namelist()
    app_paths = [n for n in names if n.endswith("/app.py") or n == "app.py"]
    base = str(Path(app_paths[0]).parent).replace("\\", "/") if app_paths else ""
    base = "" if base == "." else base.rstrip("/")
    static_dir = (base + "/" if base else "") + "static/"
    favicon_path = static_dir + "favicon.svg"
    manifest_path = static_dir + "site.webmanifest"
    changed = set()
    html_paths = [n for n in names if n.lower().endswith((".html", ".htm"))]
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename in (favicon_path, manifest_path):
            continue
        if item.filename.lower().endswith((".html", ".htm")):
            page = data.decode("utf-8", errors="replace")
            tags = (
                '<link rel="icon" type="image/svg+xml" href="/static/favicon.svg">\n'
                '<link rel="manifest" href="/static/site.webmanifest">\n'
                '<meta name="theme-color" content="#07132f">\n'
            )
            if "favicon.svg" not in page:
                page, count = re.subn(
                    r"(<head\b[^>]*>)",
                    lambda match: match.group(1) + "\n" + tags,
                    page, count=1, flags=re.I
                )
                if count:
                    data = page.encode("utf-8")
                    changed.add(item.filename)
        zout.writestr(item, data)
    zout.writestr(favicon_path, logo)
    manifest = {
        "name": "JOKER Learning Platform",
        "short_name": "JOKER",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#07132f",
        "theme_color": "#07132f",
        "icons": [{"src": "/static/favicon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}]
    }
    zout.writestr(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2))
os.replace(tmp, archive)
with ZipFile(archive) as z:
    assert favicon_path in z.namelist() and manifest_path in z.namelist()
    html_names = [n for n in z.namelist() if n.lower().endswith((".html", ".htm"))]
    if html_names and not any(b"favicon.svg" in z.read(n) for n in html_names):
        raise SystemExit("Icon files added, but no HTML template could be patched automatically.")
print(f"Branding assets added. HTML templates found: {len(html_paths)}; updated: {len(changed)}; archive size: {archive.stat().st_size} bytes")
