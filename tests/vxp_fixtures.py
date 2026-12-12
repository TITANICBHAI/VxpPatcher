"""Builders for synthetic .vxp files that follow the real MRE package layout.

A package is: payload (ELF or compressed image), a tag table, and a
certificate envelope. The tag table is a run of little-endian
``u32 id, u32 length, value`` entries ending with ``id 0, length 0``. The last
12 bytes of the file are ``u32 tag-table offset, u32 0, u32 0``.

The tag order and encodings below are what common MRE build tools emit. The
envelope is modelled two ways: 86 bytes (6-byte marker, 4-byte digest type,
64-byte signature, 4-byte offset, 8 reserved) and 150 bytes (the same with a
128-byte signature; the marker is assumed to be the same).
"""

import random
import struct
import zlib

MARKER = b"\xb4VDE10"

TAG_END = 0x00
TAG_APP_ID = 0x02
TAG_KEY_ID_INDEX = 0x03
TAG_IMSI = 0x12
TAG_IS_COMPRESSED = 0x22

FOOTERS = ("vde10", "vde10_ex", "bare")


def u32(value):
    return struct.pack("<I", value & 0xFFFFFFFF)


def ucs2(text):
    return text.encode("utf-16-le") + b"\x00\x00"


def ascii_value(text, nul=True):
    return text.encode("ascii") + (b"\x00" if nul else b"")


def name_list(values):
    """Value of the multi-language name tag (0x19) as build.py writes it."""
    out = b""
    for index, text in enumerate(values, start=1):
        encoded = text.encode("utf-16-le")
        out += u32(index) + u32(len(encoded) + 2) + encoded + b"\x00\x00"
    return out


def encode_tags(tags):
    """Encode (id, value) pairs and append the zero/zero end tag."""
    body = b"".join(u32(tag_id) + u32(len(value)) + value for tag_id, value in tags)
    return body + u32(0) + u32(0)


def mre_makefile_tags(
    imsi="1234567890",
    imsi_nul=True,
    app_id=0xFFFFFFFF,
    key_index=1,
    compressed=0,
    name="Demo",
    vendor="Test",
):
    """Tags in the order sdk/build.py emits them (imsi=None omits tag 0x12)."""
    tags = [
        (0x01, ucs2(vendor)),
        (0x04, ucs2(name)),
        (0x05, u32(1)),
        (0x0F, u32(0x100000)),
    ]
    if imsi is not None:
        tags.append((TAG_IMSI, ascii_value(imsi, nul=imsi_nul)))
    tags += [
        (0x17, ucs2("A test application")),
        (0x18, u32(0)),
        (0x19, name_list([name])),
        (0x13, b"".join(u32(perm) + u32(1) for perm in range(5000, 5026))),
    ]
    if app_id is not None:
        tags.append((TAG_APP_ID, u32(app_id)))
    if key_index is not None:
        tags.append((TAG_KEY_ID_INDEX, u32(key_index)))
    tags += [
        (0x06, u32(0) * 6),
        (0x07, u32(0) * 6),
        (0x10, u32(0)),
        (0x11, u32(8457)),
        (0x16, u32(1)),
        (0x1C, u32(0)),
        (0x21, u32(6)),
        (TAG_IS_COMPRESSED, u32(compressed)),
        (0x23, u32(1)),
        (0x25, u32(0)),
        (0x29, u32(0)),
        (0x2A, u32(0)),
        (0x2C, u32(0)),
        (0x2D, u32(0xFFFFFFFF)),
        (0x2E, ucs2("")),
        (0x2F, u32(0)),
        (0x31, u32(0)),
        (0x32, u32(0)),
        (0x33, u32(0)),
    ]
    return tags


def default_payload(size=160):
    """A deterministic stand-in for the ELF image (never parsed by the patcher)."""
    header = b"\x7fELF\x01\x01\x01\x00" + b"\x00" * 8
    body = bytes((index * 7 + 3) & 0xFF for index in range(size - len(header)))
    return header + body


def compressed_payload(size=300):
    """A zlib stream (starts 0x78 0xDA), as in compressed packages."""
    return zlib.compress(default_payload(size), 9)


def seeded_signature(length=64, seed=1234):
    rng = random.Random(seed)
    return bytes(rng.randrange(256) for _ in range(length))


def make_vxp(
    tags=None,
    payload=None,
    footer="vde10",
    signature=None,
    gap=b"",
    digest_type=1,
    reserved=b"\x00" * 8,
):
    """Assemble payload + tag table + gap + envelope.

    footer: "vde10" (86 bytes), "vde10_ex" (150 bytes, 128-byte signature) or
    "bare" (only the 12-byte ``offset, 0, 0`` tail).
    gap: extra bytes between the end tag and the envelope.
    """
    if tags is None:
        tags = mre_makefile_tags()
    if payload is None:
        payload = default_payload()
    table = encode_tags(tags)
    tags_pos = len(payload)

    if footer == "bare":
        tail = u32(tags_pos) + b"\x00" * 8
    elif footer in ("vde10", "vde10_ex"):
        sig_len = 64 if footer == "vde10" else 128
        if signature is None:
            signature = b"\x00" * sig_len
        if len(signature) != sig_len:
            raise ValueError("signature must be %d bytes for %s" % (sig_len, footer))
        if len(reserved) != 8:
            raise ValueError("reserved must be 8 bytes")
        tail = MARKER + u32(digest_type) + signature + u32(tags_pos) + reserved
    else:
        raise ValueError("unknown footer %r" % footer)

    return payload + table + gap + tail


def walk_tags(data):
    """Independent tag walk from the offset stored 12 bytes before the end.

    Returns (id, value) pairs up to, not including, the end tag.
    """
    tags = []
    pos = struct.unpack_from("<I", data, len(data) - 12)[0]
    while pos + 8 <= len(data):
        tag_id, length = struct.unpack_from("<II", data, pos)
        if tag_id == 0:
            break
        tags.append((tag_id, data[pos + 8:pos + 8 + length]))
        pos += 8 + length
    return tags


def reference_sign(data, imsi_digits):
    """Independent oracle: the signing rule of vxpsign.py.

    Tag 0x02 (>= 4 bytes) -> first four bytes 0xFF; every tag 0x12 -> ASCII
    "9" + IMSI with its length field updated. Nothing else changes. Returns
    None if there is no tag 0x12 (vxpsign refuses such files). vxp-dev-sign
    gives the same file on most inputs but not all (see the README).
    """
    value = b"9" + imsi_digits.encode("ascii")
    out = bytearray(data)
    pos = struct.unpack_from("<I", data, len(data) - 12)[0]
    edits = []
    while pos + 8 <= len(data):
        tag_id, length = struct.unpack_from("<II", data, pos)
        if tag_id == 0:
            break
        start = pos + 8
        if tag_id == TAG_APP_ID and length >= 4:
            edits.append((start, start + 4, b"\xff\xff\xff\xff", None))
        elif tag_id == TAG_IMSI:
            edits.append((start, start + length, value, pos + 4))
        pos = start + length
    if not any(edit[3] is not None for edit in edits):
        return None
    for start, end, new, length_at in sorted(edits, reverse=True):
        out[start:end] = new
        if length_at is not None:
            struct.pack_into("<I", out, length_at, len(new))
    return bytes(out)
