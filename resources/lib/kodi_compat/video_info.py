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

import xbmcgui


def apply_video_info(item: xbmcgui.ListItem, info: dict, resume: tuple[float, float] | None = None) -> None:
    """Pass video metadata and the resume position to a ListItem.

    resume is (position, total duration) in seconds. A position of 0 only sets the total duration.
    """
    if resume is not None:
        position, total = resume
        item.setProperty("TotalTime", str(float(total)))
        if position > 0:
            item.setProperty("ResumeTime", str(float(position)))

    item.setInfo("video", info)
