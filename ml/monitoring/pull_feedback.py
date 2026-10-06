"""Download manager feedback (false positives and label corrections) for retraining (CV-FR-85).

Calls ``POST /api/v1/dataset/export`` (permission ``dataset.manage``) and downloads the ZIP via
the returned signed URL. The archive contains event JSON annotations and blurred media in
CVAT-video or COCO layout, ready to import into CVAT for re-labeling.

Authentication: pass an access token (``--token`` or ``CCTV_TOKEN``) obtained from Keycloak,
or use the dev login in development (``--dev-email``).
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--api", default=os.environ.get("CCTV_API", "http://localhost:8000/api/v1"))
    ap.add_argument("--token", default=os.environ.get("CCTV_TOKEN"))
    ap.add_argument("--dev-email", default=None, help="development only: obtain a token via /auth/dev-login")
    ap.add_argument("--format", choices=["cvat_video", "coco"], default="cvat_video")
    ap.add_argument("--out", type=Path, default=Path("data/feedback.zip"))
    args = ap.parse_args(argv)
    import httpx

    with httpx.Client(timeout=120) as client:
        token = args.token
        if not token and args.dev_email:
            r = client.post(f"{args.api}/auth/dev-login", json={"email": args.dev_email})
            r.raise_for_status()
            token = r.json()["access_token"]
        if not token:
            raise SystemExit("provide --token / CCTV_TOKEN (or --dev-email in development)")
        headers = {"Authorization": f"Bearer {token}"}
        r = client.post(f"{args.api}/dataset/export", json={"format": args.format}, headers=headers)
        if r.status_code >= 400:
            raise SystemExit(f"export failed: {r.status_code} {r.text}")
        info = r.json()
        url = info["url"]
        if url.startswith("/"):
            base = args.api.split("/api/")[0]
            url = base + url
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with args.out.open("wb") as fh:
                for chunk in resp.iter_bytes():
                    fh.write(chunk)
    print(f"downloaded {info.get('count', '?')} items to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
