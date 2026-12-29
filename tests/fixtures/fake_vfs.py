"""Fake of Kodi's file system module on a temporary folder, so that tests see the real files."""

import sys
from pathlib import Path


class FakeFile:
    """Behaves like xbmcvfs.File: opening never fails, a file that cannot be opened reads empty and refuses writes."""

    def __init__(self, vfs, path, mode):
        self._vfs = vfs
        self._path = path
        self._handle = None
        if mode == "w":
            if path.parent.is_dir():
                self._handle = open(path, "wb", buffering=0)
        elif path.is_file():
            self._handle = open(path, "rb")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def write(self, data):
        if self._vfs.write_error:
            raise self._vfs.write_error
        if self._handle is None:
            return False
        raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        self._handle.write(self._vfs.damage(raw))
        return self._vfs.write_result

    def readBytes(self, numBytes=0):
        if self._vfs.read_error and self._path.name in self._vfs.unreadable:
            raise self._vfs.read_error
        return bytearray(self._handle.read(numBytes or -1)) if self._handle else bytearray()

    def read(self, numBytes=0):
        return self.readBytes(numBytes).decode("utf-8")

    def close(self):
        if self._handle:
            self._handle.close()


class FakeVfs:
    """xbmcvfs on a temporary folder. The attributes switch on single faults."""

    def __init__(self, root):
        self._root = root
        self.mkdirs_error = None
        self.can_create_folders = True
        self.write_error = None
        self.write_result = True
        self.damage = lambda raw: raw
        self.read_error = None
        self.unreadable = set()
        self.listdir_error = None
        self.delete_error = None
        self.can_delete = True
        self.deleted = []

    def translatePath(self, path):
        return path.replace("special://profile/", f"{self._root}/")

    def _local(self, path):
        return Path(self.translatePath(path))

    def File(self, filepath, mode=None):
        return FakeFile(self, self._local(filepath), mode)

    def exists(self, path):
        # Kodi only finds folders whose path ends with a slash
        return self._local(path).is_dir() if path.endswith("/") else self._local(path).is_file()

    def mkdirs(self, path):
        if self.mkdirs_error:
            raise self.mkdirs_error
        if self.can_create_folders:
            self._local(path).mkdir(parents=True, exist_ok=True)
        return self._local(path).is_dir()

    def listdir(self, path):
        if self.listdir_error:
            raise self.listdir_error
        folder = self._local(path)
        if not folder.is_dir():
            return [], []
        # Kodi guarantees no order
        children = sorted(folder.iterdir(), key=lambda child: child.name[::-1])
        return [c.name for c in children if c.is_dir()], [c.name for c in children if c.is_file()]

    def delete(self, file):
        if self.delete_error:
            raise self.delete_error
        if not self.can_delete or not self.exists(file):
            return False
        self._local(file).unlink()
        self.deleted.append(self._local(file).name)
        return True

    def install(self, monkeypatch):
        """Replace the functions of the mocked xbmcvfs module for one test."""
        for name in ("translatePath", "File", "exists", "mkdirs", "listdir", "delete"):
            monkeypatch.setattr(sys.modules["xbmcvfs"], name, getattr(self, name))
