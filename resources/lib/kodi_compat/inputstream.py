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

from urllib.parse import urlencode

import xbmcgui


def configure_widevine_dash(item: xbmcgui.ListItem, license_url: str, license_headers: dict[str, str]) -> None:
    """Set the InputStream Adaptive properties for a Widevine protected DASH stream"""

    license_config = {
        "license_server_url": license_url,
        "headers": urlencode(license_headers),
        "post_data": "R{SSM}",
        "response_data": "JBlicense",
    }

    item.setProperty("inputstream.adaptive.manifest_type", "mpd")
    item.setProperty("inputstream.adaptive.license_type", "com.widevine.alpha")
    item.setProperty("inputstream.adaptive.license_key", "|".join(list(license_config.values())))
