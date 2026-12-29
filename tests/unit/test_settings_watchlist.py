"""
Checks for the backup and restore buttons of the watchlist in resources/settings.xml.
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

SETTINGS_FILE = Path(__file__).parent.parent.parent / "resources" / "settings.xml"
EXISTING_ACTION = "delete_account_data"


def _developer_settings():
    group = ET.parse(SETTINGS_FILE).getroot().find(".//category[@id='developer_options']/group[@id='1']")
    return {setting.get("id"): setting for setting in group.findall("setting")}


def _form(setting):
    """Everything but id and texts, with the id replaced where the action names it."""
    children = [
        (child.tag, sorted(child.attrib.items()), (child.text or "").strip().replace(setting.get("id"), "<id>"))
        for child in setting
    ]
    return setting.get("type"), children


def test_backup_and_restore_follow_debug_logging():
    assert list(_developer_settings()) == [
        "debug_logging",
        "backup_watchlist",
        "restore_watchlist",
        EXISTING_ACTION,
    ]


@pytest.mark.parametrize(
    ("setting_id", "label", "help_text"),
    [("backup_watchlist", "30600", "30601"), ("restore_watchlist", "30602", "30603")],
)
def test_button_starts_the_mode_of_the_same_name(setting_id, label, help_text):
    settings = _developer_settings()

    assert setting_id in settings
    setting = settings[setting_id]
    assert setting.get("type") == "action"
    assert setting.get("label") == label
    assert setting.get("help") == help_text
    assert setting.findtext("data") == f"RunPlugin(plugin://plugin.video.crunchyroll/?mode={setting_id})"
    assert _form(setting) == _form(settings[EXISTING_ACTION])
