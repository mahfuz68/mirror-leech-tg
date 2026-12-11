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


def test_zip_concurrency_default_is_3():
    src = (ROOT / "bot/core/config_manager.py").read_text()
    line = next(
        ln.strip()
        for ln in src.splitlines()
        if ln.strip().startswith("ZIP_CONCURRENCY")
        and "=" in ln
        and "1950" not in ln
    )
    assert eval(line.split("=", 1)[1].strip()) == 3  # noqa: S102 - test-only


def _load_zip_semaphore_factory(limit):
    """Exec the real _get_zip_semaphore/_zip_semaphore from common.py."""
    import ast
    import asyncio

    src = (ROOT / "bot/helper/common.py").read_text()
    tree = ast.parse(src)
    nodes = [
        n
        for n in tree.body
        if (isinstance(n, ast.Assign) and any(
            getattr(t, "id", "") == "_zip_semaphore" for t in n.targets
        ))
        or (isinstance(n, ast.FunctionDef) and n.name == "_get_zip_semaphore")
    ]
    assert len(nodes) == 2
    code = "\n".join(ast.get_source_segment(src, n) for n in nodes)
    namespace = {
        "Semaphore": asyncio.Semaphore,
        "Config": SimpleNamespace(ZIP_CONCURRENCY=limit),
    }
    exec(code, namespace)  # noqa: S102 - test-only, loads the real source
    return namespace["_get_zip_semaphore"]


def test_zip_queue_allows_3_and_queues_the_4th():
    import asyncio

    get_sem = _load_zip_semaphore_factory(3)

    async def scenario():
        sem = get_sem()
        assert get_sem() is sem  # cached, shared by all tasks
        for _ in range(3):
            await sem.acquire()
        # 4th zip must wait...
        try:
            await asyncio.wait_for(sem.acquire(), timeout=0.1)
            raise AssertionError("4th zip should have been queued")
        except asyncio.TimeoutError:
            pass
        sem.release()
        # ...and proceeds once a slot frees up.
        await asyncio.wait_for(sem.acquire(), timeout=1)
        sem.release()

    asyncio.run(scenario())


def test_zip_queue_zero_means_unlimited():
    assert _load_zip_semaphore_factory(0)() is None


def test_proceed_compress_uses_zip_queue_and_forces_zip_for_zl():
    src = (ROOT / "bot/helper/common.py").read_text()
    assert "_get_zip_semaphore()" in src
    assert "zip_sem.acquire()" in src
    # /zl defence in depth: force compress even if not set on the task.
    assert 'getattr(self, "is_zipleech", False) and not self.compress' in src


def test_task_listener_never_uploads_raw_for_zl():
    src = (ROOT / "bot/helper/listeners/task_listener.py").read_text()
    # Zip stage runs for /zl even without -z/compress...
    assert 'if self.compress or getattr(self, "is_zipleech", False):' in src
    # ...and a failed zip aborts the task instead of uploading raw files,
    # and plain split is skipped for /zl (volumes already split at 1950).
    assert "does not upload raw files" in src
    assert 'not getattr(self, "is_zipleech", False)' in src


def _load_sevenz(captured, rc, size):
    """Exec the real SevenZ class with stubbed subprocess/filesystem."""
    import ast
    import asyncio
    from os import path as ospath
    from re import I, search as re_search

    src = (ROOT / "bot/helper/ext_utils/files_utils.py").read_text()
    tree = ast.parse(src)
    node = next(
        n
        for n in tree.body
        if isinstance(n, ast.ClassDef) and n.name == "SevenZ"
    )

    class FakeProc:
        returncode = rc
        stdout = None

        async def communicate(self):
            return b"", b"boom"

    async def fake_exec(*cmd, **kwargs):
        captured["cmd"] = list(cmd)
        proc = FakeProc()
        captured["proc"] = proc
        return proc

    async def fake_size(_path):
        return size

    async def fake_clean(_path):
        captured["cleaned"] = _path

    async def fake_exists(path):
        return ospath.exists(path)

    async def fake_listdir(path):
        from os import listdir

        return listdir(path)

    async def fake_remove(path):
        from os import remove

        remove(path)

    namespace = {
        "LOGGER": SimpleNamespace(info=lambda *a: None, error=lambda *a: None),
        "PIPE": -1,
        "I": I,
        "re_search": re_search,
        "get_path_size": fake_size,
        "clean_target": fake_clean,
        "create_subprocess_exec": fake_exec,
        "wait_for": asyncio.wait_for,
        "aiopath": SimpleNamespace(exists=fake_exists, isfile=ospath.isfile),
        "listdir": fake_listdir,
        "remove": fake_remove,
        "ospath": ospath,
    }
    exec(ast.get_source_segment(src, node), namespace)  # noqa: S102
    return namespace["SevenZ"]


def _sevenz_for(listener, cls):
    obj = cls.__new__(cls)
    obj._listener = listener
    obj._processed_bytes = 0
    obj._percentage = "0%"

    async def no_progress():
        return None

    obj._sevenz_progress = no_progress
    return obj


def _zl_listener(**kw):
    base = dict(
        equal_splits=True,  # /zl must override this to fixed volumes
        split_size=1950 * 1024 * 1024,
        is_leech=True,
        is_zipleech=True,
        is_cancelled=False,
        subproc=None,
        subsize=0,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_sevenz_splits_bigger_than_1950_into_volumes(tmp_path):
    import asyncio

    captured = {}
    cls =  _load_sevenz(captured, rc=0, size=1950 * 1024 * 1024 + 1)
    listener = _zl_listener()
    sevenz = _sevenz_for(listener, cls)
    src_file = tmp_path / "big.bin"
    src_file.write_bytes(b"x")
    up = str(tmp_path / "big.bin.zip")
    result = asyncio.run(sevenz.zip(str(src_file), up, ""))
    assert result == up
    assert f"-v{1950 * 1024 * 1024}b" in captured["cmd"]
    assert not any(c.startswith("-p") and len(c) > 2 for c in captured["cmd"])
    assert captured["cleaned"] == str(src_file)


def test_sevenz_small_file_single_zip_no_split(tmp_path):
    import asyncio

    captured = {}
    cls =  _load_sevenz(captured, rc=0, size=1024)
    sevenz = _sevenz_for(_zl_listener(), cls)
    src_file = tmp_path / "small.bin"
    src_file.write_bytes(b"x")
    result = asyncio.run(sevenz.zip(str(src_file), f"{src_file}.zip", "secret"))
    assert result == f"{src_file}.zip"
    assert not any(c.startswith("-v") for c in captured["cmd"])
    assert "-psecret" in captured["cmd"]


def test_sevenz_failed_zip_never_returns_raw_for_zl(tmp_path):
    import asyncio

    captured = {}
    cls =  _load_sevenz(captured, rc=1, size=1024)
    sevenz = _sevenz_for(_zl_listener(), cls)
    src_file = tmp_path / "f.bin"
    src_file.write_bytes(b"x")
    up = tmp_path / "f.bin.zip"
    up.write_bytes(b"partial")
    (tmp_path / "f.bin.zip.001").write_bytes(b"partial")
    result = asyncio.run(sevenz.zip(str(src_file), str(up), ""))
    # /zl: fail the task -- never hand the raw file to the uploader.
    assert result is False
    assert not up.exists() and not (tmp_path / "f.bin.zip.001").exists()
    assert src_file.exists()


def test_sevenz_failed_zip_keeps_old_fallback_for_non_zl(tmp_path):
    import asyncio

    captured = {}
    cls =  _load_sevenz(captured, rc=1, size=1024)
    sevenz = _sevenz_for(_zl_listener(is_zipleech=False), cls)
    src_file = tmp_path / "f.bin"
    src_file.write_bytes(b"x")
    result = asyncio.run(sevenz.zip(str(src_file), f"{src_file}.zip", ""))
    assert result == str(src_file)
