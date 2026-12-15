"""签名验证不需要发布密钥，也不联系 GitHub。"""

import copy
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from . import migoto


class MigotoCatalog(unittest.TestCase):
    def test_published_catalog_and_index(self):
        data = migoto.process(migoto.MANIFEST)
        index = tomllib.loads((migoto.ROOT / "resource/sources.toml").read_text())
        self.assertGreaterEqual(migoto.release_version(index), migoto.release_version(data))
        self.assertIn("version", tomllib.loads(b"\n".join(migoto.MANIFEST.read_bytes().splitlines()[:3]).decode()))

    def test_unsigned_and_modified_are_rejected(self):
        raw = migoto.MANIFEST.read_bytes()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sources.toml"
            path.write_bytes(raw.partition(b"\n")[2])
            with self.assertRaises(ValueError):
                migoto.process(path)
            path.write_bytes(raw + b"# changed\n")
            with self.assertRaises(subprocess.CalledProcessError):
                migoto.process(path)

    def test_history_is_append_only(self):
        data = migoto.process(migoto.MANIFEST)
        for name in ("overtone_releases", "overtone_compilers", "reshade_releases"):
            changed = copy.deepcopy(data)
            changed[name][0]["size"] = 1
            with self.assertRaises(ValueError):
                migoto.preserve_history(data, changed)
            changed = copy.deepcopy(data)
            changed[name].append(dict(changed[name][0]))
            migoto.preserve_history(data, changed)
            with self.assertRaises(ValueError):
                migoto.check_catalog(migoto.MANIFEST.read_bytes() + f"\n[[{name}]]\nversion='{changed[name][0]['version']}'\n".encode())

    def test_compatibility_fields_cannot_change(self):
        data = migoto.process(migoto.MANIFEST)
        changed = copy.deepcopy(data)
        wwmi = next(row for row in changed["sources"] if row["id"] == "wwmi")
        wwmi["overtone"]["version"] = "99.99.99"
        with self.assertRaises(ValueError):
            migoto.preserve_history(data, changed)
