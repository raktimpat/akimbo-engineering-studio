"""Release integrity and reproducibility regression tests (stdlib only)."""
from pathlib import Path
import tempfile
import unittest
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import release  # noqa: E402


class ReleaseTests(unittest.TestCase):
    def test_build_is_reproducible_and_verifiable(self):
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "first", Path(tmp) / "second"
            release.build(first)
            release.build(second)
            for filename in release.names():
                self.assertEqual((first / filename).read_bytes(), (second / filename).read_bytes())
            release.verify(first)

    def test_tampered_archive_is_rejected_even_with_new_checksum(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            release.build(directory)
            artifact_name, sidecar_name = release.names()
            data = (directory / artifact_name).read_bytes() + b"tampered"
            (directory / artifact_name).write_bytes(data)
            (directory / sidecar_name).write_bytes(release.checksum_bytes(data, artifact_name))
            with self.assertRaisesRegex(ValueError, "canonical source-derived archive"):
                release.verify(directory)

    def test_tampered_checksum_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            release.build(directory)
            _, sidecar_name = release.names()
            (directory / sidecar_name).write_text("wrong\n", encoding="ascii")
            with self.assertRaisesRegex(ValueError, "checksum sidecar"):
                release.verify(directory)

    def test_existing_sidecar_leaves_archive_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            artifact_name, sidecar_name = release.names()
            sidecar = directory / sidecar_name
            sidecar.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                release.build(directory)
            self.assertFalse((directory / artifact_name).exists())
            self.assertEqual(sidecar.read_bytes(), b"existing")

    def test_existing_asset_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            release.build(directory)
            with self.assertRaises(FileExistsError):
                release.build(directory)


if __name__ == "__main__":
    unittest.main()
