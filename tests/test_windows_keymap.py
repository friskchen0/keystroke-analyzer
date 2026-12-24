"""Explicit Windows scan-code / E0 / E1 identity table tests (offline)."""

from __future__ import annotations

import unittest

from keystroke_analyzer.platform.windows.keymap import (
    KEY_SPECS,
    KEY_SPEC_BY_KEY,
    KeyMapError,
    lookup_key,
    normalize_selected_keys,
    parse_key_whitelist,
    selected_raw_lookup,
)


class KeyMapTests(unittest.TestCase):
    def test_default_wasd_scan_codes_are_non_extended(self):
        for key, scan in (("W", 0x11), ("A", 0x1E), ("S", 0x1F), ("D", 0x20)):
            spec = lookup_key(scan)
            self.assertIsNotNone(spec)
            self.assertEqual(spec.key, key)
            self.assertFalse(spec.e0)
            self.assertFalse(spec.e1)

    def test_e0_scan_codes_never_alias_non_extended_keys(self):
        self.assertIsNone(lookup_key(0x20, e0=True))
        self.assertIsNone(lookup_key(0x1E, e0=True))
        self.assertEqual(lookup_key(0x1D).key, "LCTRL")
        self.assertEqual(lookup_key(0x1D, e0=True).key, "RCTRL")
        self.assertEqual(lookup_key(0x38).key, "LALT")
        self.assertEqual(lookup_key(0x38, e0=True).key, "RALT")
        self.assertEqual(lookup_key(0x1C).key, "ENTER")
        self.assertEqual(lookup_key(0x1C, e0=True).key, "NUMPADENTER")
        self.assertEqual(lookup_key(0x48, e0=True).key, "UP")
        self.assertIsNone(lookup_key(0x48))

    def test_e1_is_recognized_as_identity_but_no_p1_key_uses_it(self):
        self.assertIsNone(lookup_key(0x45, e1=True))
        self.assertIsNone(lookup_key(0x1D, e1=True))
        self.assertTrue(all(not spec.e1 for spec in KEY_SPECS))
        self.assertNotIn("PAUSE", KEY_SPEC_BY_KEY)
        self.assertNotIn("NUMLOCK", KEY_SPEC_BY_KEY)

    def test_raw_identities_and_names_are_unique(self):
        raw_identities = {spec.raw_identity for spec in KEY_SPECS}
        names = {spec.key for spec in KEY_SPECS}
        self.assertEqual(len(raw_identities), len(KEY_SPECS))
        self.assertEqual(len(names), len(KEY_SPECS))

    def test_every_arrow_is_extended_and_distinct_from_keypad(self):
        for key, scan in (
            ("UP", 0x48),
            ("DOWN", 0x50),
            ("LEFT", 0x4B),
            ("RIGHT", 0x4D),
        ):
            spec = lookup_key(scan, e0=True)
            self.assertIsNotNone(spec)
            self.assertEqual(spec.key, key)
            self.assertIsNone(lookup_key(scan))

    def test_whitelist_parsing_is_normalized_sorted_and_validated(self):
        self.assertEqual(
            normalize_selected_keys([" w", "A", "s", "D", "w"]),
            ("A", "D", "S", "W"),
        )
        self.assertEqual(parse_key_whitelist(" W, a, s,d "), ("A", "D", "S", "W"))
        for bad in ("F13", "PAUSE", "NUMLOCK"):
            with self.assertRaises(KeyMapError):
                normalize_selected_keys([bad])
        with self.assertRaises(KeyMapError):
            normalize_selected_keys([])
        with self.assertRaises(KeyMapError):
            normalize_selected_keys("WASD")
        with self.assertRaises(KeyMapError):
            parse_key_whitelist("")

    def test_selected_raw_lookup_only_contains_requested_keys(self):
        selected = selected_raw_lookup(("W", "A", "S", "D"))
        self.assertEqual(set(selected), {(0x11, False, False), (0x1E, False, False),
                                         (0x1F, False, False), (0x20, False, False)})
        self.assertEqual(selected[(0x20, False, False)].key, "D")
        self.assertNotIn((0x20, True, False), selected)


if __name__ == "__main__":
    unittest.main()
