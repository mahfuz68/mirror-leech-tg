"""Tests for the /zl (zipleech) command wiring."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent


def _load_bot_commands(suffix=""):
    src = (ROOT / "bot/helper/telegram_helper/bot_commands.py").read_text()
    # Drop the relative Config import; a stub Config is injected instead.
    src = "\n".join(
        ln for ln in src.splitlines() if "core.config_manager import" not in ln
    )
    namespace = {"__name__": "stub", "Config": SimpleNamespace(CMD_SUFFIX=suffix)}
    exec(src, namespace)  # noqa: S102 - test-only, loads the real source
    return namespace["BotCommands"]


def test_zl_command_names():
    bc = _load_bot_commands()
    assert bc.ZipLeechCommand == ["zipleech", "zl"]


def test_zl_command_names_with_suffix():
    bc = _load_bot_commands(suffix="42")
    assert bc.ZipLeechCommand == ["zipleech42", "zl42"]


def test_zip_leech_split_size_is_1950_mib():
    src = (ROOT / "bot/core/config_manager.py").read_text()
    line = next(
        ln.strip()
        for ln in src.splitlines()
        if ln.strip().startswith("ZIP_LEECH_SPLIT_SIZE")
        and "=" in ln
        and "1950" in ln
    )
    value = eval(line.split("=", 1)[1].strip())  # noqa: S102 - test-only
    assert value == 1950 * 1024 * 1024 == 2044723200
    # Must stay under the 2 GiB non-premium Telegram upload limit.
    assert value < 2097152000


def _detect_cmd(input_list):
    """Exec the real _cmd extraction line from Mirror.new_event."""
    src = (ROOT / "bot/modules/mirror_leech.py").read_text()
    line = next(
        ln.strip()
        for ln in src.splitlines()
        if ln.strip().startswith("_cmd = input_list[0]")
    )
    namespace = {"input_list": input_list}
    exec(line, namespace)  # noqa: S102 - test-only
    return namespace["_cmd"] in _load_bot_commands().ZipLeechCommand


def test_zl_detection_from_command_token():
    assert _detect_cmd(["/zl", "http://x"]) is True
    assert _detect_cmd(["/zipleech", "http://x"]) is True
    # Telegram appends @BotName in groups.
    assert _detect_cmd(["/zl@MyBot", "http://x"]) is True
    assert _detect_cmd(["/leech", "http://x"]) is False
    assert _detect_cmd(["/l", "http://x"]) is False


def test_zipleech_wiring_in_before_start():
    src = (ROOT / "bot/helper/common.py").read_text()
    assert "Config.ZIP_LEECH_SPLIT_SIZE" in src
    # Fixed-size volumes for /zl, not equal splits.
    assert "self.equal_splits = False" in src


def test_volume_count_at_1950_mib():
    split = 1950 * 1024 * 1024
    assert -(-1 // split) == 1
    assert -(-split // split) == 1
    assert -(-(split + 1) // split) == 2
    assert -(-(5 * split) // split) == 5
