"""Apply Relay install metadata to a staged copy of the static PWA."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

NAME = "VibeOne Relay"
BADGE = """
  <circle cx="751" cy="751" r="153" fill="#ffbf47" stroke="#0b0f17" stroke-width="20"/>
  <path fill="#101827" fill-rule="evenodd" d="M687 659 H757 Q820 659 820 719
    Q820 758 786 772 L832 843 H780 L741 780 H731 V843 H687 Z
    M731 697 V743 H755 Q776 743 776 720 Q776 697 755 697 Z"/>
"""
ASSET = re.compile(r'(/(?:manifest\.json|(?:favicon|icon-192|icon-512|apple-touch-icon)\.png)\?v=)\d+')


def _version(text: str) -> str:
    return ASSET.sub(r'\g<1>relay-1', text)


def apply_relay_branding(dist: Path) -> None:
    manifest = dist / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["name"] = data["short_name"] = NAME
    for icon in data["icons"]:
        icon["src"] = _version(icon["src"])
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    index = dist / "index.html"
    html = index.read_text(encoding="utf-8")
    for tag in ('name="apple-mobile-web-app-title" content="VibeOne"', '<title>VibeOne</title>'):
        if html.count(tag) != 1:
            raise ValueError(f"Expected one PWA title tag matching {tag}")
        html = html.replace(tag, tag.replace("VibeOne", NAME))
    html = html.replace("<body>", '<body data-vibeone-relay="1">', 1)
    index.write_text(_version(html), encoding="utf-8")

    worker = dist / "sw.js"
    source = worker.read_text(encoding="utf-8").replace("vibeone-shell-", "vibeone-relay-1-shell-")
    worker.write_text(_version(source), encoding="utf-8")

    svg = dist / "icon.svg"
    svg.write_text(svg.read_text(encoding="utf-8").replace("</svg>", BADGE + "</svg>"),
                   encoding="utf-8")
    for stem, size in (("apple-touch-icon", 180), ("icon-192", 192), ("icon-512", 512), ("favicon", 64)):
        subprocess.run(
            ["sips", "-s", "format", "png", "-z", str(size), str(size), str(svg),
             "--out", str(dist / f"{stem}.png")],
            check=True, stdout=subprocess.DEVNULL,
        )
    shutil.copyfile(dist / "favicon.png", dist / "favicon.ico")


if __name__ == "__main__":
    apply_relay_branding(Path(sys.argv[1]))
