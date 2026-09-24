"""Strict parser and IMSI patcher for the VDE10-footer VXP layout.

Tags in this layout are encoded as little-endian uint32 ID, uint32 length,
then value bytes. The tag table ends with ID 0 / length 0. An 86-byte footer
contains the VDE10 marker, a 64-byte signature, and the absolute tag-table
offset. Unknown or malformed layouts are rejected instead of locating metadata
by guessing from ELF section headers.
"""

import re
import struct

TRAILER_SIZE = 86
TRAILER_MARKER = b"\xb4VDE10"
SIGNATURE_LEN = 64

TAG_END = 0x00
TAG_APP_ID = 0x02
TAG_KEY_ID_INDEX = 0x03
TAG_IMSI = 0x12
TAG_IS_COMPRESSED = 0x22

DEV_APP_ID = 0xFFFFFFFF
DEV_KEY_ID_INDEX = 1


class VXPError(ValueError):
    """A VXP file or IMSI value is malformed or unsupported."""


def normalize_imsi(value):
    """Return the 16 ASCII bytes stored in tag 0x12: ``9`` + IMSI digits."""
    text = re.sub(r"[\s-]", "", str(value))
    if not re.fullmatch(r"[0-9]+", text):
        raise VXPError("IMSI must contain digits only.")
    if len(text) == 16 and text.startswith("9"):
        return text.encode("ascii")
    if 10 <= len(text) <= 15:
        return b"9" + text.encode("ascii")
    raise VXPError("IMSI must be 15 digits (you entered %d)." % len(text))


class VXPInfo:
    """Validated, read-only view of a VDE10-footer VXP file."""

    def __init__(self, data):
        data = bytes(data)
        size = len(data)
        if size < TRAILER_SIZE + 8:
            raise VXPError("This file is too small to be a valid .vxp.")

        trailer_start = size - TRAILER_SIZE
        if data[trailer_start:trailer_start + len(TRAILER_MARKER)] != TRAILER_MARKER:
            raise VXPError(
                "Unsupported or invalid VXP layout: the VDE10 trailer is missing. "
                "Nothing was changed."
            )

        tags_pos = struct.unpack_from("<I", data, size - 12)[0]
        if not 0 < tags_pos <= trailer_start - 8:
            raise VXPError("Corrupt .vxp: the tag table offset is invalid.")

        tags = []
        pos = tags_pos
        while True:
            if pos + 8 > trailer_start:
                raise VXPError("Corrupt .vxp: the tag table is not terminated.")

            tag_id, length = struct.unpack_from("<II", data, pos)
            pos += 8
            if pos + length > trailer_start:
                raise VXPError(
                    "Corrupt .vxp: tag 0x%08X runs past the tag table." % tag_id
                )

            value = data[pos:pos + length]
            tags.append((tag_id, value))
            pos += length

            if tag_id == TAG_END:
                if length != 0:
                    raise VXPError("Corrupt .vxp: the end tag must have zero length.")
                break

        if pos != trailer_start:
            raise VXPError("Corrupt .vxp: unexpected data after the tag table.")

        self.size = size
        self.tags_pos = tags_pos
        self.tags = tags
        self.trailer_int = data[trailer_start + 6:trailer_start + 10]
        self.signature = data[size - 76:size - 12]
        self.reserved = data[size - 8:]
        self.payload = data[:tags_pos]

    def get(self, tag_id):
        """Return the first value for a tag, or None if it is absent."""
        for current_id, value in self.tags:
            if current_id == tag_id:
                return value
        return None

    @property
    def compressed(self):
        value = self.get(TAG_IS_COMPRESSED)
        return value is not None and len(value) == 4 and struct.unpack("<I", value)[0] == 1


def parse_vxp(data):
    return VXPInfo(data)


def _build(payload, tags, trailer_int, tags_pos, reserved, signature):
    stream = b"".join(
        struct.pack("<II", tag_id, len(value)) + value
        for tag_id, value in tags
    )
    trailer = (
        TRAILER_MARKER
        + trailer_int
        + signature
        + struct.pack("<I", tags_pos)
        + reserved
    )
    if len(trailer) != TRAILER_SIZE:
        raise VXPError("Internal check failed: invalid trailer size.")
    return payload + stream + trailer


class VXPPatcher:
    """Patch IMSI metadata while preserving the executable payload and footer."""

    def __init__(self, vxp_data):
        self._original = bytes(vxp_data)
        self.info = VXPInfo(self._original)
        self._patched = None

    def patch_imsi(self, imsi_number):
        """Set tag 0x12, normalize app/key IDs, and clear the invalidated signature."""
        imsi = normalize_imsi(imsi_number)
        body = self.info.tags[:-1]
        end_tag = self.info.tags[-1]
        changes = []
        new_body = []
        seen_imsi = False

        for tag_id, value in body:
            if tag_id == TAG_IMSI:
                seen_imsi = True
                if value != imsi:
                    changes.append(
                        "IMSI tag 0x12: %d -> %d bytes" % (len(value), len(imsi))
                    )
                value = imsi
            elif tag_id == TAG_APP_ID and len(value) == 4:
                replacement = struct.pack("<I", DEV_APP_ID)
                if value != replacement:
                    changes.append(
                        "app id tag 0x02: 0x%08X -> 0x%08X"
                        % (struct.unpack("<I", value)[0], DEV_APP_ID)
                    )
                value = replacement
            elif tag_id == TAG_KEY_ID_INDEX and len(value) == 4:
                replacement = struct.pack("<I", DEV_KEY_ID_INDEX)
                if value != replacement:
                    changes.append(
                        "key id index tag 0x03: %d -> %d"
                        % (struct.unpack("<I", value)[0], DEV_KEY_ID_INDEX)
                    )
                value = replacement
            new_body.append((tag_id, value))

        if not seen_imsi:
            new_body.append((TAG_IMSI, imsi))
            changes.append("IMSI tag 0x12 added (the file had none)")

        cleared_signature = b"\x00" * SIGNATURE_LEN
        if self.info.signature != cleared_signature:
            changes.append("signature block cleared (it cannot stay valid after patching)")

        output = _build(
            self.info.payload,
            new_body + [end_tag],
            self.info.trailer_int,
            self.info.tags_pos,
            self.info.reserved,
            cleared_signature,
        )
        self._verify(output, imsi, new_body)
        self._patched = output
        return changes

    def get_patched_data(self):
        return self._patched if self._patched is not None else self._original

    def _verify(self, output, imsi, expected_body):
        try:
            check = VXPInfo(output)
        except VXPError as exc:
            raise VXPError("Internal check failed (%s). Nothing was produced." % exc)

        valid = (
            check.payload == self.info.payload
            and check.tags_pos == self.info.tags_pos
            and check.tags[:-1] == expected_body
            and check.tags[-1] == self.info.tags[-1]
            and check.trailer_int == self.info.trailer_int
            and check.reserved == self.info.reserved
            and check.signature == b"\x00" * SIGNATURE_LEN
            and all(value == imsi for tag_id, value in check.tags if tag_id == TAG_IMSI)
            and any(tag_id == TAG_IMSI for tag_id, _ in check.tags)
        )
        if not valid:
            raise VXPError("Internal check failed. Nothing was produced.")
