"""Shared evidence for the native amd64 cloud build and its runtime."""

import re

AMD64 = "amd64"
LINUX_AMD64 = "linux/amd64"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def cloud_platforms(artifact):
    platforms = artifact.get("platforms")
    if (type(artifact.get("schema_version")) is not int or artifact["schema_version"] != 2
            or artifact.get("execution_mode") != "CLOUD"
            or not isinstance(platforms, dict) or set(platforms) != {LINUX_AMD64}):
        raise ValueError("CLOUD mode requires a verified single-platform linux/amd64 build")

    entry = platforms[LINUX_AMD64]
    if (not isinstance(entry, dict) or set(entry) != {"manifest_digest", "config_digest", "smoke_test"}
            or entry["smoke_test"] != "native"):
        raise ValueError("Invalid native smoke test evidence for linux/amd64")
    manifest, config = entry["manifest_digest"], entry["config_digest"]
    if (not isinstance(manifest, str) or not DIGEST.fullmatch(manifest) or manifest != artifact.get("image_digest")
            or not isinstance(config, str) or not DIGEST.fullmatch(config) or config == manifest):
        raise ValueError("Invalid manifest or config digest for linux/amd64")
    return platforms


def runtime_digests(platforms):
    entry = platforms[LINUX_AMD64]
    return {entry["manifest_digest"], entry["config_digest"]}
