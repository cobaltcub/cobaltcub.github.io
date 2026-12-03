"""Check all internal links in HTML files. Run before pushing:
    python check_links.py
Exit code 0 = all good, 1 = broken links found."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent
HREF_RE = re.compile(r'(?:href|src)\s*=\s*["\']([^"\']+)["\']', re.I)


def is_external(link):
    return link.startswith(("http://", "https://", "mailto:", "tel:", "#", "javascript:"))


def main():
    broken = []
    checked = 0
    html_files = list(ROOT.rglob("*.html"))

    if not html_files:
        print("No HTML files found.")
        return 1

    for html in html_files:
        text = html.read_text(encoding="utf-8", errors="replace")
        for link in HREF_RE.findall(text):
            if is_external(link):
                continue
            # strip fragment: page.html#section -> page.html
            path_part = link.split("#", 1)[0].split("?", 1)[0]
            if not path_part:
                continue
            checked += 1
            target = (html.parent / path_part).resolve()
            if not target.exists():
                rel = html.relative_to(ROOT)
                broken.append(f"  {rel}  ->  {link}")

    print(f"Checked {checked} internal links across {len(html_files)} HTML files.")

    if broken:
        print(f"\nBROKEN ({len(broken)}):")
        for b in broken:
            print(b)
        return 1

    print("All internal links OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
