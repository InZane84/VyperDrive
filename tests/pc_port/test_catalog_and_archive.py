# SPDX-License-Identifier: MIT
import tempfile
import unittest
import zipfile
from pathlib import Path
from vyperdrive.console_library import ConsoleLibrary
from vyperdrive.archive_rom import ArchiveCache

class PortTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_catalog_uses_switch_and_deduplicates_xbox(self):
        for folder, filename in (("xbox","Game.xiso.iso"),("xbox","Game.7z"),
                                 ("switch","テスト.nro"),("switch","not-rom.txt")):
            p=self.root/folder/filename
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b"synthetic fixture")
        c=ConsoleLibrary(self.root)
        self.assertEqual([g.label for g in c.entries("Xbox")],["Game"])
        games=c.entries("Nintendo Switch")
        self.assertEqual([(g.label,g.core) for g in games],[("テスト","suyu")])

    def test_zip_payload_is_temporary_and_source_unchanged(self):
        rom=self.root/"sample.zip"
        with zipfile.ZipFile(rom,"w") as z:
            z.writestr("sample.nes",b"synthetic fixture")
        original=rom.read_bytes()
        cache=ArchiveCache(self.root/"cache")
        self.addCleanup(cache.close)
        path=cache.prepare(rom,self.root/"fceumm_libretro.dll",["nes"])
        self.assertEqual(path.read_bytes(),b"synthetic fixture")
        self.assertNotEqual(path,rom)
        cache.commit()
        self.assertEqual(original,rom.read_bytes())

    def test_zip_rejects_traversal(self):
        rom=self.root/"bad.zip"
        with zipfile.ZipFile(rom,"w") as z:
            z.writestr("../sample.nes",b"fixture")
        cache=ArchiveCache(self.root/"cache")
        self.addCleanup(cache.close)
        with self.assertRaises((OSError,ValueError,RuntimeError)):
            cache.prepare(rom,self.root/"fceumm_libretro.dll",["nes"])
        self.assertFalse((self.root/"sample.nes").exists())

    def test_favorites_recent_and_reload(self):
        from vyperdrive.game_preferences import GamePreferences
        path=self.root/"preferences.json"
        a,b=self.root/"a"/"Game.nes",self.root/"b"/"Game.nes"
        prefs=GamePreferences(path)
        self.assertTrue(prefs.toggle(a))
        prefs.mark_played(a);prefs.mark_played(b)
        prefs=GamePreferences(path)
        self.assertTrue(prefs.is_favorite(a))
        self.assertFalse(prefs.is_favorite(b))
        self.assertEqual(len(prefs.recent),2)
