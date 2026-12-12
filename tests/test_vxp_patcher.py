import contextlib
import html.parser
import importlib.util
import io
import json
import os
import random
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest import mock

from app import app
from vxp_fixtures import (
    TAG_APP_ID,
    TAG_IMSI,
    TAG_KEY_ID_INDEX,
    compressed_payload,
    default_payload,
    make_vxp,
    mre_makefile_tags,
    reference_sign,
    seeded_signature,
    u32,
    ucs2,
    walk_tags,
)
from vxp_patcher import (
    DEV_APP_ID,
    TAG_END,
    TAG_IS_COMPRESSED,
    TRAILER_SIZE,
    TRAILER_SIZE_EX,
    VXPError,
    VXPPatcher,
    normalize_imsi,
    parse_vxp,
)

IMSI = "404450123456789"
IMSI_TAG = b"9404450123456789"
IMSI_14 = "21401123456789"


def patch(data, imsi=IMSI):
    patcher = VXPPatcher(data)
    changes = patcher.patch_imsi(imsi)
    return patcher.get_patched_data(), changes, patcher.warnings


def tag_dict(data):
    return dict(walk_tags(data))


def moved_to_front(tags, tag_id):
    return [t for t in tags if t[0] == tag_id] + [t for t in tags if t[0] != tag_id]


def moved_to_back(tags, tag_id):
    return [t for t in tags if t[0] != tag_id] + [t for t in tags if t[0] == tag_id]


def realistic_files():
    """Packages laid out like real builds, plus the awkward variants."""
    std = mre_makefile_tags
    return {
        "placeholder imsi with NUL": make_vxp(std(imsi="1234567890")),
        "9-prefixed imsi with NUL": make_vxp(std(imsi="9404450123456789")),
        "already patched": make_vxp(std(imsi="9404450123456789", imsi_nul=False)),
        "store app id and key index": make_vxp(std(imsi="1234567890", app_id=0xABCD, key_index=2)),
        "no app id tag": make_vxp(std(app_id=None, key_index=None)),
        "non-zero 64-byte signature": make_vxp(signature=seeded_signature(64)),
        "150-byte envelope": make_vxp(footer="vde10_ex"),
        "150-byte envelope, signed": make_vxp(
            std(app_id=0xABCD, key_index=2),
            footer="vde10_ex",
            signature=seeded_signature(128, seed=99),
        ),
        "bare 12-byte tail": make_vxp(footer="bare"),
        "bytes between table and envelope": make_vxp(gap=b"\xaa" * 5),
        "compressed payload": make_vxp(
            std(compressed=1), payload=compressed_payload()
        ),
        "imsi tag first": make_vxp(moved_to_front(std(), TAG_IMSI)),
        "imsi tag last": make_vxp(moved_to_back(std(), TAG_IMSI)),
        "short imsi before store app id": make_vxp(std(imsi="12345", app_id=0xABCD)),
        "zero-length imsi tag": make_vxp(
            [(0x04, ucs2("x")), (TAG_IMSI, b""), (TAG_APP_ID, u32(0xABCD))]
        ),
        "two imsi tags": make_vxp(
            [(TAG_IMSI, b"old-one\x00"), (TAG_APP_ID, u32(7)), (TAG_IMSI, b"old-two-longer\x00")]
        ),
        "app id tag of 8 bytes": make_vxp(
            [(TAG_IMSI, b"x\x00"), (TAG_APP_ID, u32(5) + u32(6))]
        ),
        "app id tag of 2 bytes": make_vxp([(TAG_IMSI, b"x\x00"), (TAG_APP_ID, b"\x01\x02")]),
    }


class GoldenBytesTests(unittest.TestCase):
    def test_minimal_file_matches_hand_written_bytes(self):
        payload = b"ELFX"
        tail = struct.pack("<III", 4, 0, 0)
        before = (
            payload
            + b"\x12\x00\x00\x00" + b"\x03\x00\x00\x00" + b"ab\x00"
            + b"\x02\x00\x00\x00" + b"\x04\x00\x00\x00" + b"\x01\x00\x00\x00"
            + b"\x00" * 8
            + tail
        )
        after = (
            payload
            + b"\x12\x00\x00\x00" + b"\x10\x00\x00\x00" + b"9404450123456789"
            + b"\x02\x00\x00\x00" + b"\x04\x00\x00\x00" + b"\xff\xff\xff\xff"
            + b"\x00" * 8
            + tail
        )
        result, _, _ = patch(before)
        self.assertEqual(result, after)


class ReferenceParityTests(unittest.TestCase):
    def test_matches_the_reference_signing_rule_on_every_layout(self):
        for name, data in realistic_files().items():
            for digits in (IMSI, IMSI_14):
                expected = reference_sign(data, digits)
                with self.subTest(file=name, digits=len(digits)):
                    self.assertIsNotNone(expected)
                    result, _, _ = patch(data, digits)
                    self.assertEqual(result, expected)


class PreservationTests(unittest.TestCase):
    def test_signature_and_key_index_are_untouched(self):
        for footer, length in (("vde10", 64), ("vde10_ex", 128)):
            with self.subTest(footer=footer):
                signature = seeded_signature(length)
                data = make_vxp(
                    mre_makefile_tags(app_id=0xABCD, key_index=2),
                    footer=footer,
                    signature=signature,
                )
                result, _, _ = patch(data)
                self.assertEqual(parse_vxp(result).signature, signature)
                self.assertEqual(tag_dict(result)[TAG_KEY_ID_INDEX], u32(2))
                self.assertEqual(tag_dict(result)[TAG_APP_ID], u32(DEV_APP_ID))

    def test_payload_other_tags_and_envelope_are_unchanged(self):
        for name, data in realistic_files().items():
            with self.subTest(file=name):
                result, _, _ = patch(data)
                before, after = parse_vxp(data), parse_vxp(result)
                self.assertEqual(after.payload, before.payload)
                self.assertEqual(after.tags_pos, before.tags_pos)
                self.assertEqual(after.tail, before.tail)
                untouched = (TAG_APP_ID, TAG_IMSI, TAG_END)
                self.assertEqual(
                    [t for t in after.tags if t[0] not in untouched],
                    [t for t in before.tags if t[0] not in untouched],
                )

    def test_change_report_does_not_contain_the_imsi(self):
        _, changes, _ = patch(make_vxp(mre_makefile_tags(app_id=0xABCD)))
        self.assertEqual(
            changes,
            [
                "IMSI tag 0x12 updated (11 -> 16 bytes)",
                "app id tag 0x02: 0x0000ABCD -> 0xFFFFFFFF",
            ],
        )
        self.assertNotIn(IMSI, " ".join(changes))


class LayoutTests(unittest.TestCase):
    def test_envelope_sizes_are_recognised(self):
        self.assertEqual(parse_vxp(make_vxp()).footer_size, TRAILER_SIZE)
        self.assertEqual(parse_vxp(make_vxp(footer="vde10_ex")).footer_size, TRAILER_SIZE_EX)
        self.assertIsNone(parse_vxp(make_vxp(footer="bare")).footer_size)

    def test_envelope_fields_are_exposed(self):
        signature = seeded_signature(128, seed=5)
        info = parse_vxp(make_vxp(footer="vde10_ex", signature=signature))
        self.assertEqual(info.signature, signature)
        self.assertEqual(info.trailer_int, u32(1))
        self.assertEqual(info.reserved, b"\x00" * 8)

    def test_compressed_package_keeps_its_payload(self):
        payload = compressed_payload()
        self.assertEqual(payload[:2], b"x\xda")
        data = make_vxp(mre_makefile_tags(compressed=1), payload=payload)
        result, _, _ = patch(data)
        info = parse_vxp(result)
        self.assertTrue(info.compressed)
        self.assertEqual(info.payload, payload)
        self.assertEqual(info.get(TAG_IS_COMPRESSED), u32(1))

    def test_table_position_does_not_move(self):
        data = make_vxp()
        result, _, _ = patch(data)
        self.assertEqual(
            struct.unpack_from("<I", result, len(result) - 12),
            struct.unpack_from("<I", data, len(data) - 12),
        )


class ImsiTagTests(unittest.TestCase):
    def test_imsi_is_written_without_a_terminator(self):
        for nul in (True, False):
            with self.subTest(nul=nul):
                data = make_vxp(mre_makefile_tags(imsi="9404450123456789", imsi_nul=nul))
                result, _, _ = patch(data)
                self.assertEqual(tag_dict(result)[TAG_IMSI], IMSI_TAG)

    def test_app_id_is_set_to_the_developer_value(self):
        result, _, _ = patch(make_vxp(mre_makefile_tags(app_id=0x1234)))
        self.assertEqual(tag_dict(result)[TAG_APP_ID], u32(0xFFFFFFFF))

    def test_longer_app_id_tag_only_changes_its_first_four_bytes(self):
        data = make_vxp([(TAG_IMSI, b"x\x00"), (TAG_APP_ID, u32(5) + u32(6))])
        result, _, _ = patch(data)
        self.assertEqual(tag_dict(result)[TAG_APP_ID], u32(0xFFFFFFFF) + u32(6))

    def test_short_app_id_tag_is_left_alone_with_a_warning(self):
        data = make_vxp([(TAG_IMSI, b"x\x00"), (TAG_APP_ID, b"\x01\x02")])
        result, _, warnings = patch(data)
        self.assertEqual(tag_dict(result)[TAG_APP_ID], b"\x01\x02")
        self.assertTrue(any("0x02" in w for w in warnings))

    def test_missing_app_id_tag_warns_but_still_patches_the_imsi(self):
        data = make_vxp(mre_makefile_tags(app_id=None, key_index=None))
        result, _, warnings = patch(data)
        self.assertNotIn(TAG_APP_ID, tag_dict(result))
        self.assertEqual(tag_dict(result)[TAG_IMSI], IMSI_TAG)
        self.assertTrue(any("0x02" in w for w in warnings))

    def test_every_imsi_tag_is_replaced(self):
        data = make_vxp(
            [(TAG_IMSI, b"old-one\x00"), (TAG_APP_ID, u32(7)), (TAG_IMSI, b"old-two-longer\x00")]
        )
        result, _, _ = patch(data)
        self.assertEqual(
            [v for t, v in walk_tags(result) if t == TAG_IMSI], [IMSI_TAG, IMSI_TAG]
        )

    def test_zero_length_imsi_tag_is_filled(self):
        data = make_vxp([(TAG_IMSI, b""), (TAG_APP_ID, u32(1))])
        result, _, _ = patch(data)
        self.assertEqual(walk_tags(result), [(TAG_IMSI, IMSI_TAG), (TAG_APP_ID, u32(0xFFFFFFFF))])

    def test_missing_imsi_tag_is_added_before_the_end_tag(self):
        data = make_vxp(mre_makefile_tags(imsi=None))
        result, changes, warnings = patch(data)
        self.assertEqual(walk_tags(result)[-1], (TAG_IMSI, IMSI_TAG))
        self.assertEqual(len(result), len(data) + 8 + len(IMSI_TAG))
        self.assertEqual(parse_vxp(result).tags_pos, parse_vxp(data).tags_pos)
        self.assertTrue(any("added" in c for c in changes))
        self.assertTrue(warnings)

    def test_patching_twice_with_the_same_imsi_changes_nothing(self):
        first, _, _ = patch(make_vxp())
        second, changes, warnings = patch(first)
        self.assertEqual(second, first)
        self.assertEqual(changes, [])
        self.assertEqual(warnings, [])

    def test_a_patched_file_can_be_patched_for_another_sim(self):
        original = make_vxp()
        first, _, _ = patch(original)
        second, _, _ = patch(first, "310260123456789")
        self.assertEqual(second, reference_sign(original, "310260123456789"))

    def test_unpatched_patcher_returns_the_original(self):
        data = make_vxp()
        self.assertEqual(VXPPatcher(data).get_patched_data(), data)


class NormalizeImsiTests(unittest.TestCase):
    def test_adds_the_nine_prefix(self):
        self.assertEqual(normalize_imsi(IMSI), IMSI_TAG)

    def test_accepts_fourteen_digits(self):
        self.assertEqual(normalize_imsi(IMSI_14), b"9" + IMSI_14.encode())

    def test_ignores_spaces_and_hyphens(self):
        self.assertEqual(normalize_imsi(" 404-45 0123456789\n"), IMSI_TAG)

    def test_keeps_an_existing_prefix(self):
        self.assertEqual(normalize_imsi("9404450123456789"), IMSI_TAG)

    def test_an_imsi_that_starts_with_nine_still_gets_the_prefix(self):
        # The tag always holds "9" + IMSI. vxpsign.py does this too; vxp-dev-sign skips the
        # prefix when the IMSI itself starts with 9, which would make the phone's comparison fail.
        self.assertEqual(normalize_imsi("901550123456789"), b"9901550123456789")
        self.assertEqual(normalize_imsi("90155012345678"), b"990155012345678")

    def test_accepts_an_integer(self):
        self.assertEqual(normalize_imsi(404450123456789), IMSI_TAG)

    def test_rejects_wrong_lengths(self):
        for text in ("", "1" * 13, "1" * 17, "4" * 16):
            with self.subTest(text=text):
                with self.assertRaises(VXPError):
                    normalize_imsi(text)

    def test_length_message_says_what_is_accepted(self):
        with self.assertRaisesRegex(VXPError, "14 or 15 digits"):
            normalize_imsi("1" * 13)

    def test_rejects_non_digits_and_non_ascii_digits(self):
        for text in ("40445012345678a", "٤" + "04450123456789", "4044501234567.9"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(VXPError, "digits only"):
                    normalize_imsi(text)


class RejectionTests(unittest.TestCase):
    def test_rejects_tiny_files(self):
        for data in (b"", b"x" * 20):
            with self.subTest(size=len(data)):
                with self.assertRaisesRegex(VXPError, "too small"):
                    VXPPatcher(data)

    def test_rejects_bad_table_offsets(self):
        good = make_vxp()
        limit = len(good) - 12
        for bad in (0, limit - 7, limit, len(good), 0xFFFFFFFF):
            with self.subTest(offset=bad):
                data = bytearray(good)
                struct.pack_into("<I", data, limit, bad)
                with self.assertRaisesRegex(VXPError, "tag table offset"):
                    VXPPatcher(bytes(data))

    def test_rejects_an_offset_that_points_into_the_payload(self):
        data = bytearray(make_vxp())
        struct.pack_into("<I", data, len(data) - 12, 10)
        with self.assertRaises(VXPError):
            VXPPatcher(bytes(data))

    def test_rejects_an_unterminated_table(self):
        payload = default_payload()
        data = payload + u32(0x04) + u32(2) + b"ab" + u32(len(payload)) + b"\x00" * 8
        with self.assertRaisesRegex(VXPError, "not terminated"):
            VXPPatcher(data)

    def test_rejects_a_tag_that_runs_past_the_table(self):
        payload = default_payload()
        data = payload + u32(0x04) + u32(100) + b"ab" + u32(len(payload)) + b"\x00" * 8
        with self.assertRaisesRegex(VXPError, "runs past"):
            VXPPatcher(data)

    def test_rejects_an_end_tag_with_data(self):
        payload = default_payload()
        data = payload + u32(0) + u32(1) + b"x" + u32(len(payload)) + b"\x00" * 8
        with self.assertRaisesRegex(VXPError, "end tag must have zero length"):
            VXPPatcher(data)

    def test_rejects_absurd_tag_counts(self):
        data = make_vxp([(0x01, b"")] * 2000)
        with self.assertRaisesRegex(VXPError, "too many"):
            VXPPatcher(data)

    def test_rejects_files_without_app_id_or_imsi_tags(self):
        data = make_vxp([(0x04, ucs2("only a name"))])
        patcher = VXPPatcher(data)
        with self.assertRaisesRegex(VXPError, "does not look like an MRE application"):
            patcher.patch_imsi(IMSI)
        self.assertEqual(patcher.get_patched_data(), data)

    def test_bad_imsi_leaves_the_file_unpatched(self):
        data = make_vxp()
        patcher = VXPPatcher(data)
        with self.assertRaises(VXPError):
            patcher.patch_imsi("123")
        self.assertEqual(patcher.get_patched_data(), data)


class ResultCheckTests(unittest.TestCase):
    """The patcher compares its own result with the plan and refuses to return anything else."""

    def setUp(self):
        self.source = make_vxp()
        self.patcher = VXPPatcher(self.source)
        self.patcher.patch_imsi(IMSI)
        self.good = self.patcher.get_patched_data()

    def flipped(self, offset):
        data = bytearray(self.good)
        data[offset] ^= 0x01
        return bytes(data)

    def test_the_real_result_passes_the_check(self):
        self.patcher._verify(self.good, IMSI_TAG)

    def test_a_changed_payload_fails_the_check(self):
        with self.assertRaises(VXPError):
            self.patcher._verify(self.flipped(0), IMSI_TAG)

    def test_a_changed_signature_fails_the_check(self):
        with self.assertRaises(VXPError):
            self.patcher._verify(self.flipped(len(self.good) - 30), IMSI_TAG)

    def test_a_different_imsi_value_fails_the_check(self):
        with self.assertRaises(VXPError):
            self.patcher._verify(self.good, b"9000000000000000")

    def test_an_unreadable_result_fails_the_check(self):
        with self.assertRaises(VXPError):
            self.patcher._verify(b"\x00" * 64, IMSI_TAG)

    def test_nothing_is_returned_when_the_check_fails(self):
        patcher = VXPPatcher(self.source)
        with mock.patch.object(VXPPatcher, "_verify", side_effect=VXPError("forced")):
            with self.assertRaises(VXPError):
                patcher.patch_imsi(IMSI)
        self.assertEqual(patcher.get_patched_data(), self.source)


def load_compare_tool():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "compare_reference.py")
    spec = importlib.util.spec_from_file_location("compare_reference", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CompareToolTests(unittest.TestCase):
    def setUp(self):
        self.tool = load_compare_tool()
        self.original = make_vxp(
            mre_makefile_tags(app_id=0xABCD, key_index=2), signature=seeded_signature(64)
        )

    def test_identical_output_is_reported_as_identical(self):
        identical, lines = self.tool.compare(
            self.original, reference_sign(self.original, IMSI), IMSI
        )
        self.assertTrue(identical)
        self.assertIn("Identical", lines[0])

    def test_a_different_tag_is_pointed_out(self):
        other = bytearray(reference_sign(self.original, IMSI))
        # put the original app id back, as a tool that skipped tag 0x02 would
        start = next(
            s for tag_id, s, _ in parse_vxp(bytes(other)).entries if tag_id == TAG_APP_ID
        )
        other[start:start + 4] = u32(0xABCD)
        identical, lines = self.tool.compare(self.original, bytes(other), IMSI)
        self.assertFalse(identical)
        self.assertTrue(any(line.startswith("Tag #") and "0x02" in line for line in lines))

    def test_a_non_vxp_file_is_reported(self):
        identical, lines = self.tool.compare(self.original, b"not a vxp at all", IMSI)
        self.assertFalse(identical)
        self.assertTrue(any("does not parse" in line for line in lines))

    def test_command_line_exit_codes(self):
        with tempfile.TemporaryDirectory() as folder:
            original = os.path.join(folder, "original.vxp")
            same = os.path.join(folder, "same.vxp")
            with open(original, "wb") as handle:
                handle.write(self.original)
            with open(same, "wb") as handle:
                handle.write(reference_sign(self.original, IMSI))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(self.tool.main(["tool", original, same, IMSI]), 0)
                self.assertEqual(self.tool.main(["tool", original, original, IMSI]), 1)
                self.assertEqual(self.tool.main(["tool", original, same, "123"]), 2)
                self.assertEqual(
                    self.tool.main(["tool", original, os.path.join(folder, "none"), IMSI]), 2
                )
                self.assertEqual(self.tool.main(["tool"]), 2)


class FuzzTests(unittest.TestCase):
    def test_corruption_only_ever_raises_vxp_error(self):
        rng = random.Random(20251107)
        seeds = [
            make_vxp(),
            make_vxp(footer="vde10_ex", signature=seeded_signature(128)),
            make_vxp(footer="bare"),
            make_vxp(mre_makefile_tags(imsi=None)),
        ]
        patched = 0
        for _ in range(800):
            data = bytearray(rng.choice(seeds))
            for _ in range(rng.randrange(1, 6)):
                if rng.random() < 0.3:
                    pos = rng.randrange(len(data))
                else:
                    pos = rng.randrange(max(0, len(data) - 400), len(data))
                data[pos] = rng.randrange(256)
            if rng.random() < 0.2:
                del data[rng.randrange(len(data)):]
            try:
                patcher = VXPPatcher(bytes(data))
                patcher.patch_imsi(IMSI)
            except VXPError:
                continue
            patched += 1
            tags = parse_vxp(patcher.get_patched_data()).tags
            self.assertTrue(any(t == TAG_IMSI and v == IMSI_TAG for t, v in tags))
        self.assertGreater(patched, 100)


class FlaskRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def post(self, data, name="sample.vxp", imsi=IMSI, **extra):
        form = {"imsi": imsi}
        if data is not None:
            form["vxp_file"] = (io.BytesIO(data), name)
        form.update(extra)
        return self.client.post("/patch", data=form, content_type="multipart/form-data")

    def assert_error(self, response, text):
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Content-Disposition", response.headers)
        self.assertIn(text.encode(), response.data)

    def test_returns_a_patched_download(self):
        source = make_vxp()
        response = self.post(source)
        self.assertEqual(response.status_code, 200)
        self.assertIn("sample_patched.vxp", response.headers["Content-Disposition"])
        self.assertEqual(tag_dict(response.data)[TAG_IMSI], IMSI_TAG)
        self.assertEqual(response.data, reference_sign(source, IMSI))

    def test_download_name_is_cleaned_up(self):
        response = self.post(make_vxp(), name="../../evil.vxp")
        self.assertEqual(
            response.headers["Content-Disposition"], "attachment; filename=evil_patched.vxp"
        )

    def test_accepts_every_supported_layout(self):
        # The patcher warns about these two, so the page refuses them (see the
        # test_refuses_* tests below) instead of handing back a download.
        refused = {"no app id tag", "app id tag of 2 bytes"}
        for name, source in realistic_files().items():
            if name in refused:
                continue
            with self.subTest(file=name):
                response = self.post(source)
                self.assertEqual(response.data, reference_sign(source, IMSI))

    def test_accepts_a_fourteen_digit_imsi(self):
        response = self.post(make_vxp(), imsi=IMSI_14)
        self.assertEqual(tag_dict(response.data)[TAG_IMSI], b"9" + IMSI_14.encode())

    def test_rejects_a_short_imsi(self):
        self.assert_error(self.post(make_vxp(), imsi="1234567890"), "14 or 15 digits")

    def test_rejects_non_ascii_digits(self):
        self.assert_error(self.post(make_vxp(), imsi="٤" + IMSI[1:]), "digits only")

    def test_requires_an_imsi(self):
        self.assert_error(self.post(make_vxp(), imsi=""), "IMSI number is required")

    def test_requires_a_file(self):
        self.assert_error(self.post(None), "No file uploaded")

    def test_rejects_other_extensions(self):
        self.assert_error(self.post(make_vxp(), name="sample.bin"), "Only .vxp files")

    def test_rejects_uploads_over_the_size_limit(self):
        response = self.post(b"\x00" * (17 * 1024 * 1024))
        self.assertEqual(response.status_code, 413)

    def test_large_uploads_under_the_limit_are_judged_on_their_content(self):
        self.assert_error(self.post(b"\x00" * (15 * 1024 * 1024)), "Nothing was changed")

    def test_reports_unsupported_files_without_a_download(self):
        self.assert_error(self.post(b"\x7fELF" + b"\x00" * 200), "Nothing was changed")

    def test_unexpected_errors_do_not_leak_details(self):
        with mock.patch("app.VXPPatcher", side_effect=RuntimeError("secret detail 42")):
            with self.assertLogs(app.logger, level="ERROR"):
                response = self.post(make_vxp())
        self.assert_error(response, "Something went wrong")
        self.assertNotIn(b"secret detail", response.data)

    def test_refuses_a_file_without_an_imsi_tag(self):
        response = self.post(make_vxp(mre_makefile_tags(imsi=None)))
        self.assert_error(response, "was not patched")
        self.assertIn(b"0x12", response.data)

    def test_refuses_a_file_without_an_app_id_tag(self):
        response = self.post(make_vxp(mre_makefile_tags(app_id=None, key_index=None)))
        self.assert_error(response, "was not patched")
        self.assertIn(b"0x02", response.data)

    def test_refuses_a_file_with_a_short_app_id_tag(self):
        response = self.post(make_vxp([(TAG_IMSI, b"x\x00"), (TAG_APP_ID, b"\x01\x02")]))
        self.assert_error(response, "was not patched")
        self.assertIn(b"0x02", response.data)

    def test_form_page_matches_the_accepted_imsi_lengths(self):
        page = self.client.get("/").data
        self.assertIn(b'pattern="[0-9]{14,15}"', page)
        self.assertIn(b"14-digit", page)
        self.assertNotIn(b"processes files locally", page)
        self.assertIn(b"IMEI", page)


class _FormPage(html.parser.HTMLParser):
    """Picks the inline script and the IMSI box's maxlength out of the form page."""

    def __init__(self):
        super().__init__()
        self.script = ""
        self.imsi_maxlength = None
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self._in_script = True
        if tag == "input" and attrs.get("id") == "imsi" and attrs.get("maxlength") is not None:
            self.imsi_maxlength = int(attrs["maxlength"])

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script:
            self.script += data


class ImsiFieldScriptTests(unittest.TestCase):
    """What a visitor is left with after pasting into the IMSI box and pressing Patch.

    The page's own script runs under Node against a small stand-in for the page
    (tests/imsi_field_harness.js), so these are skipped where Node is missing.
    A browser cuts pasted text to the box's maxlength before the script sees it,
    and that attribute counts every character, spaces and dashes included.
    """

    HARNESS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "imsi_field_harness.js")

    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        if cls.node is None:
            raise unittest.SkipTest("Node.js is not installed")
        page = _FormPage()
        page.feed(app.test_client().get("/").get_data(as_text=True))
        cls.script = page.script
        cls.maxlength = page.imsi_maxlength

    def paste_and_submit(self, pastes):
        request = json.dumps({"script": self.script, "maxlength": self.maxlength, "pastes": pastes})
        done = subprocess.run(
            [self.node, self.HARNESS],
            input=request,
            capture_output=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_pasted_values_are_kept_whole_and_judged_by_their_digits(self):
        cases = [
            # pasted text, box afterwards, is the submit stopped?
            ("404450123456789", "404450123456789", False),
            ("21401123456789", "21401123456789", False),
            ("404450 123456789", "404450123456789", False),  # 16 characters, 15 digits
            ("404-450-123456-789", "404450123456789", False),  # 18 characters, 15 digits
            ("abc4044501234567x89", "404450123456789", False),  # letters are dropped
            ("4044501234567", "4044501234567", True),  # 13 digits
            ("9404450123456789", "9404450123456789", True),  # 16 digits: the 9 is already in
            ("1234567890123456789", "1234567890123456789", True),  # 19 digits: a SIM card number?
        ]
        results = self.paste_and_submit([pasted for pasted, _, _ in cases])
        self.assertEqual(len(results), len(cases))
        for (pasted, value, stopped), result in zip(cases, results):
            with self.subTest(pasted=pasted):
                self.assertEqual(result["value"], value)
                self.assertEqual(result["blocked"], stopped)
                if stopped:
                    self.assertIn(str(len(value)), result["alert"])


if __name__ == "__main__":
    unittest.main()
