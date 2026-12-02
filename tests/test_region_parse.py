"""Region hints from node names, and the offline MaxMind reader.

Both are pure functions over bytes and strings, so they run anywhere the
regression job runs (Linux, Windows, Python 3.9): no network, no client.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import _geo


def _field(type_num, payload):
    """One MaxMind data field: control byte, then any extended size, then bytes."""
    size = len(payload)
    if size < 29:
        return bytes([(type_num << 5) | size]) + payload
    if size < 285:
        return bytes([(type_num << 5) | 29, size - 29]) + payload
    raise ValueError("fixture field too large")


def _enc(value):
    if isinstance(value, str):
        return _field(2, value.encode())
    if isinstance(value, int):
        return _field(6, value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big"))
    if isinstance(value, dict):
        body = b"".join(_enc(k) + _enc(v) for k, v in value.items())
        assert len(value) < 29
        return bytes([(7 << 5) | len(value)]) + body
    raise TypeError(type(value))


def build_mmdb(records):
    """Minimal IPv4 database with two leaves: MSB 0 -> record 0, MSB 1 -> record 1.

    A tree record holding data is `node_count + 16 + offset`, and the reader
    resolves it at `tree_size + (value - node_count)`, so the 16 byte separator
    between tree and data section cancels out.
    """
    node_count = 1
    record_size = 24
    node_size = record_size * 2 // 8
    tree_size = node_count * node_size
    base = node_count + 16

    tree = bytearray(node_size)
    tree[0:3] = (base + 0).to_bytes(3, "big")
    tree[3:6] = (base + len(_enc(records[0]))).to_bytes(3, "big")

    body = b"".join(_enc(r) for r in records)
    meta = _enc({
        "binary_format_major_version": 2,
        "binary_format_minor_version": 0,
        "build_epoch": 0,
        "database_type": "Test-Country",
        "ip_version": 4,
        "node_count": node_count,
        "record_size": record_size,
    })
    sep = b"\x00" * 16
    assert len(tree) == tree_size
    return bytes(tree) + sep + body + _geo.MMDB.MARKER + meta


class NameToRegionTests(unittest.TestCase):
    def test_flag_emoji_wins(self):
        self.assertEqual(_geo.parse_region("🇯🇵 日本 东京 01")[0], "JP")
        self.assertEqual(_geo.parse_region("🇭🇰 香港 IPLC 02")[0], "HK")

    def test_chinese_keyword_without_flag(self):
        self.assertEqual(_geo.parse_region("美国 洛杉矶 高倍率")[0], "US")
        self.assertEqual(_geo.parse_region("新加坡 03")[0], "SG")

    def test_ascii_code_needs_word_boundaries(self):
        self.assertEqual(_geo.parse_region("JP-01")[0], "JP")
        self.assertIsNone(_geo.parse_region("business-plan")[0])
        self.assertIsNone(_geo.parse_region("100GB")[0])

    def test_advertisement_names_are_not_nodes(self):
        self.assertTrue(any(word in "剩余流量：100GB" for word in _geo.AD_WORDS))
        self.assertFalse(any(word in "🇯🇵 日本 东京 01" for word in _geo.AD_WORDS))

    def test_flag_roundtrip(self):
        self.assertEqual(_geo.flag_of("JP"), "🇯🇵")
        self.assertEqual(_geo.flag_of(None), "")


class MmdbReaderTests(unittest.TestCase):
    def _reader(self, records):
        raw = build_mmdb(records)
        handle = tempfile.NamedTemporaryFile(suffix=".mmdb", delete=False)
        handle.write(raw)
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return _geo.MMDB(handle.name)

    def test_reads_a_record_out_of_a_minimal_database(self):
        db = self._reader([
            {"country": {"iso_code": "JP", "names": {"en": "Japan", "zh-CN": "日本"}}},
            {"country": {"iso_code": "US", "names": {"en": "United States"}}},
        ])
        self.assertEqual(db.lookup("0.0.0.0")["country"]["iso_code"], "JP")
        self.assertEqual(db.lookup("128.0.0.0")["country"]["iso_code"], "US")

    def test_rejects_a_file_without_the_marker(self):
        handle = tempfile.NamedTemporaryFile(suffix=".mmdb", delete=False)
        handle.write(b"not a maxmind database")
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        with self.assertRaises(ValueError):
            _geo.MMDB(handle.name)

    def test_missing_library_degrades_instead_of_raising(self):
        db = _geo.GeoDB(country=Path("/nonexistent/Country.mmdb"),
                        asn=Path("/nonexistent/ASN.mmdb"))
        self.assertFalse(db.ready)
        self.assertEqual(db.country_of("8.8.8.8"), (None, "库中无记录"))
        self.assertEqual(db.asn_of("8.8.8.8"), (None, ""))


if __name__ == "__main__":
    unittest.main()
