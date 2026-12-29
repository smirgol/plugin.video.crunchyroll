"""Tests ensuring version dependent Kodi APIs are only used inside the compat layer."""

from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent
RESOURCES_LIB = PROJECT_ROOT / "resources" / "lib"
COMPAT_LAYER = RESOURCES_LIB / "kodi_compat"


@pytest.mark.parametrize(
    "api_name",
    [
        "inputstream.adaptive.license_type",
        "inputstream.adaptive.license_key",
        "inputstream.adaptive.manifest_type",
        "inputstream.adaptive.drm",
    ],
)
def test_versioned_kodi_api_only_in_compat_layer(api_name):
    failures = [
        str(path.relative_to(PROJECT_ROOT))
        for path in RESOURCES_LIB.rglob("*.py")
        if COMPAT_LAYER not in path.parents and api_name in path.read_text(encoding="utf-8")
    ]
    assert not failures, f"{api_name} used outside of kodi_compat in: {failures}"


def _code_without_comment_lines(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


@pytest.mark.parametrize(
    "api_name",
    [
        ".setInfo(",
        '"TotalTime"',
        '"ResumeTime"',
    ],
)
def test_video_info_api_only_in_compat_layer(api_name):
    failures = [
        str(path.relative_to(PROJECT_ROOT))
        for path in RESOURCES_LIB.rglob("*.py")
        if COMPAT_LAYER not in path.parents and api_name in _code_without_comment_lines(path)
    ]
    assert not failures, f"{api_name} used outside of kodi_compat in: {failures}"
