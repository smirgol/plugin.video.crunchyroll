"""Tests for the version dependent InputStream Adaptive properties."""

import json
from unittest.mock import MagicMock, patch

import pytest
import xbmc

from resources.lib.kodi_compat import configure_widevine_dash

EXPECTED_DRM = {
    "com.widevine.alpha": {
        "force_single_session": True,
        "priority": 1,
        "license": {
            "server_url": "https://example.com/license",
            "req_headers": "User-Agent=a+b",
            "unwrapper": "json,base64",
            "unwrapper_params": {"path_data": "license", "path_data_traverse": True},
        },
    }
}


def properties(item):
    return {c.args[0]: c.args[1] for c in item.setProperty.call_args_list}


def configure_item(**addon_behaviour):
    item = MagicMock()

    with patch("xbmcaddon.Addon", **addon_behaviour):
        configure_widevine_dash(item, "https://example.com/license", {"User-Agent": "a b"})

    return item


def configure_item_for_version(isa_version):
    addon = MagicMock()
    addon.getAddonInfo.return_value = isa_version

    return configure_item(return_value=addon)


def assert_drm_property_only(item):
    props = properties(item)
    assert set(props) == {"inputstream.adaptive.drm"}
    assert json.loads(props["inputstream.adaptive.drm"]) == EXPECTED_DRM


def warning_count(mock_log):
    return sum(1 for c in mock_log.call_args_list if c.args[1:] == (xbmc.LOGWARNING,))


@pytest.mark.parametrize("isa_version", ["19.0.7", "20.3.18", "21.5.9+ds", "21.5.26", "22.1.4"])
def test_legacy_properties(isa_version):
    item = configure_item_for_version(isa_version)

    assert properties(item) == {
        "inputstream.adaptive.manifest_type": "mpd",
        "inputstream.adaptive.license_type": "com.widevine.alpha",
        "inputstream.adaptive.license_key": "https://example.com/license|User-Agent=a+b|R{SSM}|JBlicense",
    }


@pytest.mark.parametrize("isa_version", ["22.1.5", "22.1.10", "22.3.24", "22.3.24~beta1", "23.0.1"])
def test_drm_property(isa_version):
    item = configure_item_for_version(isa_version)

    assert_drm_property_only(item)


@pytest.mark.parametrize("isa_version", ["", "unknown"])
def test_unreadable_version_uses_drm_property(isa_version):
    with patch.object(xbmc, "log") as mock_log:
        item = configure_item_for_version(isa_version)

    assert_drm_property_only(item)
    assert warning_count(mock_log) == 1


def test_missing_isa_addon_uses_drm_property():
    with patch.object(xbmc, "log") as mock_log:
        item = configure_item(side_effect=RuntimeError)

    assert_drm_property_only(item)
    assert warning_count(mock_log) == 1


def fake_addon(addon_id=None):
    version = "21.5.26" if addon_id == "inputstream.adaptive" else "22.3.24"
    addon = MagicMock()
    addon.getAddonInfo.side_effect = lambda key: version if key == "version" else "unknown"

    return addon


def test_reads_version_of_inputstream_adaptive():
    item = MagicMock()

    with patch("xbmcaddon.Addon", side_effect=fake_addon) as mock_addon:
        configure_widevine_dash(item, "https://example.com/license", {"User-Agent": "a b"})

    assert properties(item) == {
        "inputstream.adaptive.manifest_type": "mpd",
        "inputstream.adaptive.license_type": "com.widevine.alpha",
        "inputstream.adaptive.license_key": "https://example.com/license|User-Agent=a+b|R{SSM}|JBlicense",
    }
    mock_addon.assert_called_with("inputstream.adaptive")


@pytest.mark.parametrize("isa_version", ["21.5.26", "22.3.24"])
def test_readable_version_logs_no_warning(isa_version):
    with patch.object(xbmc, "log") as mock_log:
        configure_item_for_version(isa_version)

    assert warning_count(mock_log) == 0
