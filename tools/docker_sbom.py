"""Add the source-built FFmpeg to the Trivy CycloneDX inventory."""

import json
import re
import sys
from pathlib import Path


def main() -> None:
    dockerfile = Path("deploy/docker/Dockerfile").read_text()
    match = re.search(
        r"^ADD --checksum=sha256:([a-f0-9]{64}) "
        r"(https://ffmpeg.org/releases/ffmpeg-([0-9.]+)\.tar\.xz) ",
        dockerfile,
        re.MULTILINE,
    )
    if not match:
        raise ValueError("missing pinned FFmpeg source")
    checksum, url, version = match.groups()
    bom = json.load(sys.stdin)
    names = {component["name"] for component in bom["components"]}
    if not {"tini", "voxmancer"} <= names:
        raise ValueError("incomplete Debian or Python inventory")
    if names.intersection({"libxml2", "libmbedcrypto16", "librist4"}):
        raise ValueError("unexpected multimedia dependency")
    ref = f"pkg:generic/ffmpeg@{version}"
    bom["components"].append(
        {
            "type": "application",
            "name": "ffmpeg",
            "version": version,
            "bom-ref": ref,
            "purl": ref,
            "licenses": [{"license": {"id": "LGPL-2.1-or-later"}}],
            "externalReferences": [
                {
                    "type": "source-distribution",
                    "url": url,
                    "hashes": [{"alg": "SHA-256", "content": checksum}],
                }
            ],
        }
    )
    root = bom["metadata"]["component"]["bom-ref"]
    dependency = next(entry for entry in bom["dependencies"] if entry["ref"] == root)
    dependency["dependsOn"].append(ref)
    json.dump(bom, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
