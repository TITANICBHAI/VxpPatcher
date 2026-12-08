"""Bind an MRE .vxp package to a SIM's IMSI (Nokia Series 30+ developer signing).

A .vxp is a payload (an ELF image or a compressed image), a tag table and a
certificate envelope. The tag table is a run of little-endian
``u32 id, u32 length, value`` entries that ends with ``id 0, length 0``. The
last 12 bytes of the file are ``u32 tag-table offset, u32 0, u32 0``. Both
certificate headers (64-byte and 128-byte signature) end with the table
offset and 8 reserved bytes, so the table is located from the end of the file
and the envelope itself is not required.

Developer signing changes exactly two tags and nothing else:

* tag 0x02 (application ID) becomes 0xFFFFFFFF
* tag 0x12 (IMSI) becomes the ASCII text ``9`` + IMSI, length field updated

The payload, every other tag, the signature and the envelope are kept
byte-for-byte.
"""

import re
import struct

TAG_END = 0x00
TAG_APP_ID = 0x02
TAG_KEY_ID_INDEX = 0x03
TAG_IMSI = 0x12
TAG_IS_COMPRESSED = 0x22

DEV_APP_ID = 0xFFFFFFFF
_DEV_APP_ID_BYTES = struct.pack("<I", DEV_APP_ID)

TRAILER_MARKER = b"\xb4VDE10"
TRAILER_SIZE = 86
TRAILER_SIZE_EX = 150
SIGNATURE_LEN = 64
SIGNATURE_LEN_EX = 128
OFFSET_FROM_END = 12

MIN_IMSI_DIGITS = 14
MAX_IMSI_DIGITS = 15
MAX_TAGS = 1024


class VXPError(ValueError):
    """A VXP file or IMSI value is malformed or unsupported."""


def normalize_imsi(value):
    """Return the ASCII bytes stored in tag 0x12: ``9`` followed by the IMSI digits.

    Spaces and hyphens are ignored. A 16-digit value that already starts with
    ``9`` is taken as an IMSI that carries the prefix.
    """
    text = re.sub(r"[\s-]", "", str(value))
    if not re.fullmatch(r"[0-9]+", text):
        raise VXPError("IMSI must contain digits only.")
    if MIN_IMSI_DIGITS <= len(text) <= MAX_IMSI_DIGITS:
        return b"9" + text.encode("ascii")
    if len(text) == MAX_IMSI_DIGITS + 1 and text.startswith("9"):
        return text.encode("ascii")
    raise VXPError(
        "IMSI must be 14 or 15 digits (you entered %d)." % len(text)
    )


class VXPInfo:
    """Validated, read-only view of a .vxp file."""

    def __init__(self, data):
        data = bytes(data)
        size = len(data)
        limit = size - OFFSET_FROM_END
        if limit < 1 + 8:
            raise VXPError("This file is too small to be a valid .vxp.")

        tags_pos = struct.unpack_from("<I", data, limit)[0]
        if not 0 < tags_pos <= limit - 8:
            raise VXPError(
                "Corrupt or unsupported .vxp: the tag table offset is invalid. "
                "Nothing was changed."
            )

        entries = []
        pos = tags_pos
        while True:
            if pos + 8 > limit:
                raise VXPError("Corrupt .vxp: the tag table is not terminated.")
            tag_id, length = struct.unpack_from("<II", data, pos)
            if tag_id == TAG_END:
                if length != 0:
                    raise VXPError("Corrupt .vxp: the end tag must have zero length.")
                break
            if length > limit - (pos + 8):
                raise VXPError(
                    "Corrupt .vxp: tag 0x%02X runs past the tag table." % tag_id
                )
            if len(entries) >= MAX_TAGS:
                raise VXPError("Corrupt .vxp: the tag table has too many entries.")
            entries.append((tag_id, pos + 8, length))
            pos += 8 + length

        self.size = size
        self.tags_pos = tags_pos
        self.end_pos = pos
        self.entries = entries
        self.tags = [
            (tag_id, data[start:start + length]) for tag_id, start, length in entries
        ] + [(TAG_END, b"")]
        self.payload = data[:tags_pos]
        self.tail = data[pos + 8:]

        self.footer_size = None
        self.trailer_int = None
        self.signature = None
        self.reserved = None
        for footer_size, sig_len in (
            (TRAILER_SIZE, SIGNATURE_LEN),
            (TRAILER_SIZE_EX, SIGNATURE_LEN_EX),
        ):
            start = size - footer_size
            if start >= pos + 8 and data[start:start + len(TRAILER_MARKER)] == TRAILER_MARKER:
                sig_start = start + len(TRAILER_MARKER) + 4
                self.footer_size = footer_size
                self.trailer_int = data[start + len(TRAILER_MARKER):sig_start]
                self.signature = data[sig_start:sig_start + sig_len]
                self.reserved = data[size - 8:]
                break

    def get(self, tag_id):
        """Return the first value for a tag, or None if it is absent."""
        for current_id, value in self.tags:
            if current_id == tag_id and current_id != TAG_END:
                return value
        return None

    @property
    def compressed(self):
        value = self.get(TAG_IS_COMPRESSED)
        return value is not None and len(value) == 4 and struct.unpack("<I", value)[0] == 1


def parse_vxp(data):
    return VXPInfo(data)


class VXPPatcher:
    """Apply developer (IMSI) signing while preserving everything else."""

    def __init__(self, vxp_data):
        self._original = bytes(vxp_data)
        self.info = VXPInfo(self._original)
        self._patched = None
        self.warnings = []

    def patch_imsi(self, imsi_number):
        """Set tag 0x02 and tag 0x12; return a list describing what changed."""
        imsi = normalize_imsi(imsi_number)
        info = self.info
        has_app_id = any(tag_id == TAG_APP_ID for tag_id, _, _ in info.entries)
        has_imsi = any(tag_id == TAG_IMSI for tag_id, _, _ in info.entries)
        if not has_app_id and not has_imsi:
            raise VXPError(
                "This file has no application-ID (0x02) or IMSI (0x12) tag, so it "
                "does not look like an MRE application. Nothing was changed."
            )

        changes = []
        warnings = []
        edits = []
        for tag_id, start, length in info.entries:
            value = self._original[start:start + length]
            if tag_id == TAG_APP_ID:
                if length < 4:
                    warnings.append(
                        "Application-ID tag 0x02 is only %d bytes long and was left as it is."
                        % length
                    )
                elif value[:4] != _DEV_APP_ID_BYTES:
                    edits.append((start, start + 4, _DEV_APP_ID_BYTES, None))
                    changes.append(
                        "app id tag 0x02: 0x%08X -> 0x%08X"
                        % (struct.unpack("<I", value[:4])[0], DEV_APP_ID)
                    )
            elif tag_id == TAG_IMSI and value != imsi:
                edits.append((start, start + length, imsi, start - 4))
                changes.append(
                    "IMSI tag 0x12 updated (%d -> %d bytes)" % (length, len(imsi))
                )

        if not has_app_id:
            warnings.append(
                "This file has no application-ID tag (0x02), so it could not be set "
                "to 0xFFFFFFFF."
            )

        out = bytearray(self._original)
        for start, end, new, length_at in sorted(edits, reverse=True):
            out[start:end] = new
            if length_at is not None:
                struct.pack_into("<I", out, length_at, len(new))

        if not has_imsi:
            out[info.end_pos:info.end_pos] = struct.pack("<II", TAG_IMSI, len(imsi)) + imsi
            changes.append("IMSI tag 0x12 added (the file had none)")
            warnings.append("The file had no IMSI tag, so one was added. This is untested on a phone.")

        output = bytes(out)
        self._verify(output, imsi)
        self._patched = output
        self.warnings = warnings
        return changes

    def get_patched_data(self):
        return self._patched if self._patched is not None else self._original

    def _verify(self, output, imsi):
        try:
            check = VXPInfo(output)
        except VXPError as exc:
            raise VXPError("Internal check failed (%s). Nothing was produced." % exc)

        expected = []
        for tag_id, value in self.info.tags[:-1]:
            if tag_id == TAG_IMSI:
                value = imsi
            elif tag_id == TAG_APP_ID and len(value) >= 4:
                value = _DEV_APP_ID_BYTES + value[4:]
            expected.append((tag_id, value))
        if not any(tag_id == TAG_IMSI for tag_id, _ in expected):
            expected.append((TAG_IMSI, imsi))

        valid = (
            check.payload == self.info.payload
            and check.tags_pos == self.info.tags_pos
            and check.tags[:-1] == expected
            and check.tags[-1] == (TAG_END, b"")
            and check.tail == self.info.tail
        )
        if not valid:
            raise VXPError("Internal check failed. Nothing was produced.")
