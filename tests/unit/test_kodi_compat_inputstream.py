"""Tests for the version dependent InputStream Adaptive properties."""

from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.parametrize("isa_version", ["19.0.7", "20.3.18", "21.5.26"])
def test_legacy_properties(isa_version):
    # imported here so a missing package fails this test only, not the collection of the whole run
    from resources.lib.kodi_compat import configure_widevine_dash

    item = MagicMock()

    with patch("xbmcaddon.Addon") as mock_addon:
        mock_addon.return_value.getAddonInfo.return_value = isa_version
        configure_widevine_dash(item, "https://example.com/license", {"User-Agent": "a b"})

    properties = {c.args[0]: c.args[1] for c in item.setProperty.call_args_list}
    assert properties == {
        "inputstream.adaptive.manifest_type": "mpd",
        "inputstream.adaptive.license_type": "com.widevine.alpha",
        "inputstream.adaptive.license_key": "https://example.com/license|User-Agent=a+b|R{SSM}|JBlicense",
    }
