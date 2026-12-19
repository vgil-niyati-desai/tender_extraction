"""Rebuild the two eProc date-extension notices as amendment text files.

Same method as the bake-off's build_prompt.py (``dates()``): strip the HTML tags of the eProc 2.0 tender page
snapshot, keep the tender number / reference line and the "Date Schedule" line, and prefix the publication note.
No model call. Usage (read-only on the snapshot folder):
    python3 -I build_amendments.py <bihar-ites>/updates/2026-11-29 <out_dir>
"""
import html
import re
import sys
from pathlib import Path


def dates(f: Path) -> str:
    t = html.unescape(re.sub(r"<[^>]+>", " ", f.read_text()))
    t = re.sub(r"\s+", " ", t)
    m = re.search(r"Bid Submission Start Date .*?Bid Open Date \S+ \S+ \S+", t)
    ref = re.search(r"Tender No\. (\d+) Tender Reference No\. (.*?) Procurement", t)
    return f"eProc 2.0 System Tender No. {ref.group(1)}, Tender Reference No. {ref.group(2)}\nDate Schedule: {m.group(0)}"


def main(updates: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    notices = [
        ("eProc-extension-1_published-29-10-2026.txt", "closed-58263662", "29-10-2026"),
        ("eProc-extension-2_published-10-11-2026.txt", "live-58470153", "10-11-2026"),
    ]
    for name, folder, published in notices:
        src = next((updates / folder).glob("*.html"))
        body = f"[Date extension notice published {published} on eProc 2.0]\n{dates(src)}\n"
        (out / name).write_text(body)
        print(name, len(body), "chars")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
