# SPDX-License-Identifier: MIT
import os
import tempfile
import unittest
from pathlib import Path

from unittest.mock import patch

from vyperdrive.save_identity import import_legacy_save, legacy_migration_notice, legacy_save_path_for, save_path_for


class SaveIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.saves = self.root / "saves"
        self.a = self.root / "a" / "Game.bin"
        self.b = self.root / "b" / "Game.bin"
        self.core_a = self.root / "cores" / "Core.so"
        self.core_b = self.root / "other" / "Core.so"
        for p in (self.a, self.b, self.core_a, self.core_b):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"content")

    def save(self, rom=None, core=None, suffix=".srm"):
        return save_path_for(
            self.saves, self.a if rom is None else rom,
            core_path=self.core_a if core is None else core,
            core_name="Core", suffix=suffix,
        )

    def test_same_stem_different_dir(self):
        pa, pb = self.save(self.a), self.save(self.b)
        self.assertNotEqual(pa, pb)
        pa.write_bytes(b"A")
        pb.write_bytes(b"B")
        self.assertEqual(pa.read_bytes(), b"A")
        self.assertEqual(pb.read_bytes(), b"B")

    def test_same_stem_different_extension(self):
        self.assertNotEqual(self.save(), self.save(self.a.with_suffix(".cue")))

    def test_same_core_basename_different_library_dir(self):
        self.assertNotEqual(self.save(), self.save(core=self.core_b))

    def test_stable_repeat(self):
        self.assertEqual(self.save(), self.save())

    def test_relative_alias(self):
        self.assertEqual(self.save(), self.save(Path(os.path.relpath(self.a))))

    def test_dot_component_alias(self):
        self.assertEqual(self.save(), self.save(self.root / "b" / ".." / "a" / "Game.bin"))

    def test_rom_symlink_alias(self):
        link = self.root / "alias.rom"
        try:
            link.symlink_to(self.a)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertEqual(self.save(), self.save(link))

    def test_core_symlink_alias(self):
        link = self.root / "other-core.so"
        try:
            link.symlink_to(self.core_a)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertEqual(self.save(), self.save(core=link))

    def test_slots_distinct(self):
        self.assertNotEqual(self.save(suffix=".ss0"), self.save(suffix=".ss1"))
        self.assertNotEqual(self.save(), self.save(suffix=".ss0"))
        self.assertEqual(self.save().stem, self.save(suffix=".ss0").stem)
        self.assertNotEqual(self.save(self.a, suffix=".ss0"), self.save(self.b, suffix=".ss0"))

    def test_long_unicode_names_bounded(self):
        rom = self.root / ("日本語" * 60 + ".bin")
        path = self.save(rom)
        self.assertLess(len(path.name), 120)
        self.assertTrue(path.name.isascii())

    def test_name_only_fallback_collision(self):
        def fallback(name):
            return save_path_for(self.saves, self.a, core_path=None, core_name=name, suffix=".srm")
        self.assertNotEqual(fallback("Core!"), fallback("Core?"))

    def test_invalid_suffix(self):
        with self.assertRaises(ValueError):
            self.save(suffix="/../escape")

    def test_legacy_stem_name_exact_and_untouched(self):
        old = legacy_save_path_for(self.saves, self.a, core_name="Core!", suffix=".srm")
        self.assertEqual(old, self.saves / "core" / "Game.srm")
        old.parent.mkdir(parents=True)
        old.write_bytes(b"previous")
        new = save_path_for(self.saves, self.a, core_path=self.core_a, core_name="Core!", suffix=".srm")
        new.write_bytes(b"candidate")
        self.assertEqual(old.read_bytes(), b"previous")
        self.assertNotEqual(old, new)

    def test_ambiguous_legacy_notice_and_never_auto_import(self):
        old = legacy_save_path_for(self.saves, self.a, core_name="Core", suffix=".ss0")
        old.parent.mkdir(parents=True)
        old.write_bytes(b"could belong to either game")
        new_a, new_b = self.save(self.a, suffix=".ss0"), self.save(self.b, suffix=".ss0")
        for target in (new_a, new_b):
            msg = legacy_migration_notice(old, target)
            self.assertIn("identity is ambiguous", msg)
            self.assertIn(str(old), msg)
            self.assertIn(str(target), msg)
            self.assertFalse(target.exists())
        # Explicit copy only for selected game; no fallback for the other.
        new_a.write_bytes(old.read_bytes())
        self.assertIsNone(legacy_migration_notice(old, new_a))
        self.assertIsNotNone(legacy_migration_notice(old, new_b))
        self.assertTrue(old.is_file())

    def test_no_legacy_notice_when_absent(self):
        old = legacy_save_path_for(self.saves, self.a, core_name="Core", suffix=".srm")
        self.assertIsNone(legacy_migration_notice(old, self.save()))

    def test_namespace_cannot_collide_with_legacy_slug(self):
        old = legacy_save_path_for(self.saves, self.a, core_name="by-path-v1", suffix=".srm")
        self.assertNotEqual(old.parent, self.save().parent)

    def legacy_file(self):
        old = legacy_save_path_for(self.saves, self.a, core_name="Core", suffix=".srm")
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"previous-progress")
        return old

    def test_import_requires_explicit_confirmation(self):
        old, new = self.legacy_file(), self.save()
        with self.assertRaises(ValueError):
            import_legacy_save(old, new)
        self.assertFalse(new.exists())
        self.assertEqual(old.read_bytes(), b"previous-progress")

    def test_import_preserves_original(self):
        old, new = self.legacy_file(), self.save()
        import_legacy_save(old, new, confirmed=True)
        self.assertEqual(new.read_bytes(), old.read_bytes())
        self.assertTrue(old.is_file())
        self.assertFalse(list(new.parent.glob("*.tmp")))

    def test_import_never_overwrites_existing_save(self):
        old, new = self.legacy_file(), self.save()
        new.write_bytes(b"new-progress")
        with self.assertRaises(FileExistsError):
            import_legacy_save(old, new, confirmed=True)
        self.assertEqual(new.read_bytes(), b"new-progress")
        self.assertEqual(old.read_bytes(), b"previous-progress")

    def test_import_refuses_mismatched_slot(self):
        old = self.legacy_file()
        with self.assertRaises(ValueError):
            import_legacy_save(old, self.save(suffix=".ss0"), confirmed=True)

    def test_import_refuses_unversioned_target(self):
        old = self.legacy_file()
        with self.assertRaises(ValueError):
            import_legacy_save(old, old.with_name("Another.srm"), confirmed=True)

    def test_import_atomic_race_never_overwrites(self):
        old, new = self.legacy_file(), self.save()
        real_link = os.link
        def create_racing_target(src, target):
            Path(target).write_bytes(b"another-writer")
            return real_link(src, target)
        with patch("vyperdrive.save_identity.os.link", side_effect=create_racing_target):
            with self.assertRaises(FileExistsError):
                import_legacy_save(old, new, confirmed=True)
        self.assertEqual(new.read_bytes(), b"another-writer")
        self.assertEqual(old.read_bytes(), b"previous-progress")
        self.assertFalse(list(new.parent.glob("*.tmp")))

    def test_import_io_failure_cleans_temporary_file(self):
        old, new = self.legacy_file(), self.save()
        def write_and_fail(src, dst):
            dst.write(b"partial")
            raise OSError("simulated full disk")
        with patch("vyperdrive.save_identity.shutil.copyfileobj", side_effect=write_and_fail):
            with self.assertRaises(OSError):
                import_legacy_save(old, new, confirmed=True)
        self.assertFalse(new.exists())
        self.assertFalse(list(new.parent.glob("*.tmp")))
        self.assertEqual(old.read_bytes(), b"previous-progress")

    def test_import_fails_safely_when_hardlink_unsupported(self):
        old, new = self.legacy_file(), self.save()
        with patch("vyperdrive.save_identity.os.link", side_effect=OSError("unsupported")):
            with self.assertRaises(OSError):
                import_legacy_save(old, new, confirmed=True)
        self.assertFalse(new.exists())
        self.assertFalse(list(new.parent.glob("*.tmp")))
        self.assertEqual(old.read_bytes(), b"previous-progress")


if __name__ == "__main__":
    unittest.main(verbosity=2)
