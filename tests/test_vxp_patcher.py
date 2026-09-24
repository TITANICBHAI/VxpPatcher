import io
import struct
import unittest
import zlib

from app import app
from vxp_patcher import (
    DEV_APP_ID,
    DEV_KEY_ID_INDEX,
    TAG_END,
    TAG_IMSI,
    TAG_IS_COMPRESSED,
    TRAILER_MARKER,
    TRAILER_SIZE,
    VXPError,
    VXPPatcher,
    parse_vxp,
)


def make_vxp(tags, payload=b"\x7fELFsynthetic-payload", signature=b"S" * 64):
    """Build a synthetic file matching the trailer-based layout under test."""
    tag_table = b"".join(
        struct.pack("<II", tag_id, len(value)) + value
        for tag_id, value in tags + [(TAG_END, b"")]
    )
    trailer = (
        TRAILER_MARKER
        + struct.pack("<I", 1)
        + signature
        + struct.pack("<I", len(payload))
        + b"\x00" * 8
    )
    assert len(trailer) == TRAILER_SIZE
    return payload + tag_table + trailer


class VXPParserTests(unittest.TestCase):
    def test_updates_existing_imsi_and_normalizes_ids(self):
        payload = b"\x7fELFpayload-is-untouched"
        original = make_vxp(
            [
                (0x02, struct.pack("<I", 17)),
                (0x03, struct.pack("<I", 99)),
                (TAG_IMSI, b"old-imsi"),
                (0x04, b"app-name"),
            ],
            payload=payload,
            signature=b"X" * 64,
        )

        patcher = VXPPatcher(original)
        patcher.patch_imsi("404450123456789")
        result = parse_vxp(patcher.get_patched_data())

        self.assertEqual(result.payload, payload)
        self.assertEqual(result.get(0x02), struct.pack("<I", DEV_APP_ID))
        self.assertEqual(result.get(0x03), struct.pack("<I", DEV_KEY_ID_INDEX))
        self.assertEqual(result.get(TAG_IMSI), b"9404450123456789")
        self.assertEqual(result.signature, b"\x00" * 64)
        self.assertEqual(result.get(0x04), b"app-name")

    def test_adds_missing_imsi_before_end_tag(self):
        original = make_vxp([(0x04, b"app-name")])
        patcher = VXPPatcher(original)
        patcher.patch_imsi("404450123456789")

        result = parse_vxp(patcher.get_patched_data())
        self.assertEqual(result.tags[-2], (TAG_IMSI, b"9404450123456789"))
        self.assertEqual(result.tags[-1], (TAG_END, b""))
        self.assertEqual(result.tags_pos, len(result.payload))

    def test_already_patched_file_is_stable(self):
        original = make_vxp(
            [
                (0x02, struct.pack("<I", DEV_APP_ID)),
                (0x03, struct.pack("<I", DEV_KEY_ID_INDEX)),
                (TAG_IMSI, b"9404450123456789"),
            ],
            signature=b"\x00" * 64,
        )
        patcher = VXPPatcher(original)
        self.assertEqual(patcher.patch_imsi("404450123456789"), [])
        self.assertEqual(patcher.get_patched_data(), original)

    def test_compressed_payload_is_preserved_while_tags_are_patched(self):
        payload = zlib.compress(b"\x7fELFcompressed-test-payload")
        original = make_vxp(
            [(TAG_IS_COMPRESSED, struct.pack("<I", 1))],
            payload=payload,
        )
        patcher = VXPPatcher(original)
        patcher.patch_imsi("404450123456789")

        result = parse_vxp(patcher.get_patched_data())
        self.assertTrue(result.compressed)
        self.assertEqual(result.payload, payload)

    def test_rejects_missing_trailer(self):
        with self.assertRaisesRegex(VXPError, "VDE10 trailer"):
            VXPPatcher(b"\x7fELF" + b"\x00" * 120)

    def test_rejects_invalid_tag_table_offset(self):
        data = bytearray(make_vxp([(0x04, b"app")]))
        struct.pack_into("<I", data, len(data) - 12, 0xFFFFFFFF)
        with self.assertRaisesRegex(VXPError, "tag table offset"):
            parse_vxp(data)

    def test_rejects_nonzero_end_tag_length(self):
        payload = b"\x7fELFsynthetic-payload"
        malformed_tags = struct.pack("<II", TAG_END, 1) + b"x"
        trailer = (
            TRAILER_MARKER
            + struct.pack("<I", 1)
            + b"S" * 64
            + struct.pack("<I", len(payload))
            + b"\x00" * 8
        )
        data = payload + malformed_tags + trailer
        with self.assertRaisesRegex(VXPError, "end tag must have zero length"):
            parse_vxp(data)

    def test_rejects_imsi_with_non_ascii_digits(self):
        patcher = VXPPatcher(make_vxp([]))
        with self.assertRaisesRegex(VXPError, "digits only"):
            patcher.patch_imsi("٤04450123456789")


class FlaskRouteTests(unittest.TestCase):
    def test_patch_route_returns_a_patched_download(self):
        client = app.test_client()
        source = make_vxp([(0x04, b"synthetic-app")])
        response = client.post(
            "/patch",
            data={
                "imsi": "404450123456789",
                "vxp_file": (io.BytesIO(source), "sample.vxp"),
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("sample_patched.vxp", response.headers["Content-Disposition"])
        self.assertEqual(parse_vxp(response.data).get(TAG_IMSI), b"9404450123456789")


if __name__ == "__main__":
    unittest.main()
