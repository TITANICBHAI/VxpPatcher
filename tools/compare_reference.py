"""Compare this patcher with the output of another tool (for example vxpatch.luxferre.top).

Usage:
    python tools/compare_reference.py ORIGINAL.vxp OTHER_PATCHED.vxp IMSI

ORIGINAL.vxp is patched with this project's patcher and the result is compared
byte for byte with OTHER_PATCHED.vxp, which must be the same original patched
by the other tool for the same IMSI.

Exit status: 0 identical, 1 different, 2 a file or the IMSI could not be used.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vxp_patcher import VXPError, VXPPatcher, parse_vxp  # noqa: E402


def describe(entry):
    if entry is None:
        return "missing"
    tag_id, value = entry
    shown = value[:24].hex() + ("..." if len(value) > 24 else "")
    return "0x%02X (%d bytes: %s)" % (tag_id, len(value), shown)


def compare(original, other, imsi):
    """Return (identical, report_lines)."""
    patcher = VXPPatcher(original)
    patcher.patch_imsi(imsi)
    mine = patcher.get_patched_data()
    if mine == other:
        return True, ["Identical: the other output matches this patcher byte for byte."]

    lines = ["Different: %d bytes from this patcher, %d bytes from the other tool." % (len(mine), len(other))]
    try:
        theirs = parse_vxp(other)
    except VXPError as exc:
        lines.append("The other file does not parse as a .vxp: %s" % exc)
        return False, lines

    ours = parse_vxp(mine)
    if ours.payload != theirs.payload:
        lines.append("The payload (everything before the tag table) differs.")
    for index in range(max(len(ours.tags), len(theirs.tags))):
        a = ours.tags[index] if index < len(ours.tags) else None
        b = theirs.tags[index] if index < len(theirs.tags) else None
        if a != b:
            lines.append("Tag #%d: this patcher %s; other tool %s" % (index, describe(a), describe(b)))
    if ours.tail != theirs.tail:
        lines.append(
            "Bytes after the tag table differ (%d vs %d bytes)." % (len(ours.tail), len(theirs.tail))
        )
    return False, lines


def main(argv):
    if len(argv) != 4:
        print(__doc__.strip())
        return 2
    try:
        with open(argv[1], "rb") as handle:
            original = handle.read()
        with open(argv[2], "rb") as handle:
            other = handle.read()
        identical, lines = compare(original, other, argv[3])
    except (OSError, VXPError) as exc:
        print("Error: %s" % exc)
        return 2
    print("\n".join(lines))
    return 0 if identical else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
