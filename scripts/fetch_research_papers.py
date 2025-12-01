"""Opt-in download of the exact publisher PDFs used in grounding evaluation."""

import argparse
import hashlib
import json
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", required=True)
    parser.add_argument("--output", type=Path, default=Path("runs/research-papers"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    records = json.loads((root / "examples/evaluation/papers.json").read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=True, timeout=60) as client:
        for record in records:
            path = args.output / (record["id"] + ".pdf")
            if path.exists():
                content = path.read_bytes()
            else:
                content = bytearray()
                with client.stream("GET", record["pdf_url"]) as response:
                    response.raise_for_status()
                    for chunk in response.iter_bytes():
                        content.extend(chunk)
                        if len(content) > 20 * 1024 * 1024:
                            raise SystemExit("Research PDF exceeds the download budget.")
            if hashlib.sha256(content).hexdigest() != record["sha256"]:
                raise SystemExit(
                    f"{record['id']}: PDF changed; register its new version explicitly."
                )
            if not content.startswith(b"%PDF-"):
                raise SystemExit("Publisher did not return a PDF.")
            if not path.exists():
                path.write_bytes(content)
            print(f"Verified {record['id']}: {record['sha256']}")


if __name__ == "__main__":
    main()
