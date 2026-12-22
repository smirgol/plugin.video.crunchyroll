# Crunchyroll
# Copyright (C) 2023 smirgol
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

from __future__ import annotations

import json
import re
from urllib.parse import urlencode

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib.utils.logging import crunchy_log

# from this InputStream Adaptive version on, DRM is configured through the single "drm" JSON property
_DRM_PROPERTY_SINCE = (22, 1, 5)


def configure_widevine_dash(item: xbmcgui.ListItem, license_url: str, license_headers: dict[str, str]) -> None:
    """Set the InputStream Adaptive properties for a Widevine protected DASH stream"""

    version = _installed_isa_version()
    if version is None:
        crunchy_log("Unknown InputStream Adaptive version, using the drm property", xbmc.LOGWARNING)

    if version is None or version >= _DRM_PROPERTY_SINCE:
        _set_drm_property(item, license_url, license_headers)
    else:
        _set_legacy_properties(item, license_url, license_headers)


def _installed_isa_version() -> tuple[int, ...] | None:
    try:
        version = xbmcaddon.Addon("inputstream.adaptive").getAddonInfo("version")
    except RuntimeError:
        return None

    # suffixes like "+ds" or "~beta1" are ignored
    match = re.match(r"\d+(?:\.\d+)*", version)
    if match is None:
        return None

    return tuple(int(part) for part in match.group().split("."))


def _set_drm_property(item: xbmcgui.ListItem, license_url: str, license_headers: dict[str, str]) -> None:
    drm_config = {
        "com.widevine.alpha": {
            "priority": 1,
            "force_single_session": True,
            "license": {
                "server_url": license_url,
                "req_headers": urlencode(license_headers),
                "unwrapper": "json,base64",
                "unwrapper_params": {"path_data": "license", "path_data_traverse": True},
            },
        }
    }

    item.setProperty("inputstream.adaptive.drm", json.dumps(drm_config))


def _set_legacy_properties(item: xbmcgui.ListItem, license_url: str, license_headers: dict[str, str]) -> None:
    license_config = {
        "license_server_url": license_url,
        "headers": urlencode(license_headers),
        "post_data": "R{SSM}",
        "response_data": "JBlicense",
    }

    item.setProperty("inputstream.adaptive.manifest_type", "mpd")
    item.setProperty("inputstream.adaptive.license_type", "com.widevine.alpha")
    item.setProperty("inputstream.adaptive.license_key", "|".join(list(license_config.values())))
