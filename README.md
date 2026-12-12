# VXP Patcher

A web-based tool that binds a MediaTek MRE `.vxp` app to your SIM's IMSI. Nokia Series 30+ phones refuse to run a `.vxp` unless it carries the IMSI of the SIM that is in the phone.

## Features

- Simple HTML interface (the form works on feature-phone browsers without JavaScript)
- Server-side VXP file processing
- Changes only the two tags the IMSI binding needs and keeps every other byte of the file (see Technical Details)
- Instant download of patched files
- Docker support for easy deployment

## What is VXP?

VXP files are executable applications for MediaTek's MRE (MAUI Runtime Environment) platform, used on Nokia S30+ feature phones. These phones require apps to be signed with your SIM card's IMSI number to run.

## How to Use

1. Find the IMSI of the SIM the phone will use. It is usually 15 digits.
   - On Android: Settings → About phone → SIM status. The path differs between phones and some do not show the IMSI.
   - SIM info apps can show it on Android 9 or older. From Android 10 ordinary apps cannot read it.
   - Do not use the IMEI. Dialing `*#06#` shows the IMEI, and on many Android versions so does `adb shell service call iphonesubinfo 1`. An IMEI also has 15 digits, but a file patched with it will not match your SIM.

2. Visit the website and enter the IMSI (spaces and hyphens are ignored)

3. Upload your .vxp file

4. Click "Patch!" and download the patched file

5. Copy the patched VXP to your phone's SD card and install it. The phone checks the SIM in slot 1, or the SIM in slot 2 when slot 1 is empty.

## Privacy

Your IMSI and the file are sent to the server that runs this app, patched, and sent straight back. The app does not store or log them, but whoever hosts it can see the traffic it receives. For full privacy run your own copy (see Local Development).

## Local Development

```bash
pip install -r requirements.txt
python app.py
```

Visit `http://localhost:5000`

### Tests

```bash
pip install pytest
python -m pytest
```

## Docker Deployment

### Build and Run

```bash
docker build -t vxp-patcher .
docker run -p 5000:5000 vxp-patcher
```

### Deploy on Render

**Option 1: Using render.yaml (Recommended - One-Click Deploy)**
1. Push this repository to GitHub
2. Go to [Render Dashboard](https://dashboard.render.com/)
3. Click "New +" → "Blueprint"
4. Connect your GitHub repository
5. Render will automatically detect `render.yaml` and configure everything
6. Click "Apply" to deploy

**Option 2: Manual Setup**
1. Push this repository to GitHub
2. Go to [Render Dashboard](https://dashboard.render.com/)
3. Click "New +" → "Web Service"
4. Connect your GitHub repository
5. Render will automatically detect the Dockerfile
6. Click "Create Web Service"

Render will build and deploy your application automatically!

## Configuration

### Timeouts
- Request timeout: 300 seconds (5 minutes) - handles slow uploads/downloads
- File size limit: 16MB maximum
- Keep-alive: 5 seconds for persistent connections

### Environment Variables

- `PORT` - Server port (default: 5000)
- `SESSION_SECRET` - Flask session secret (auto-generated on Render)

## Which Phones Need This

Nokia Series 30+ phones only run an MRE app that is signed for the SIM's IMSI. The Legacy Portable Computing Wiki documents the signature/IMSI requirement for the Nokia 230, and for the Nokia 220 on current firmware (early firmware can bypass it). The earlier model list in this README had no source and was removed, and this project has not run patched files on a phone.

## Technical Details

A `.vxp` is a payload (an ELF or compressed image), a tag table and a certificate envelope. The tag table is a run of little-endian `u32 id, u32 length, value` entries that ends with a zero id and a zero length. The last 12 bytes of the file are `u32 table offset, u32 0, u32 0`. The MRE SDK defines two certificate headers (64-byte and 128-byte signature); both end with the table offset and 8 reserved bytes, so the patcher finds the table from the end of the file and does not need the envelope. It does not guess the metadata location from ELF section headers. A file whose table is out of bounds, unterminated or missing is rejected without producing a download.

For developer (IMSI-bound) signing the patcher changes exactly two tags:

- Tag `0x02`, the application ID, becomes `0xFFFFFFFF`. Only the first four bytes change. If the tag is missing or shorter than four bytes the patcher cannot do this and records a warning, and the web page then refuses the file: it says the file was not patched and offers no download.
- Tag `0x12`, the IMSI, becomes the ASCII text `9` followed by the IMSI digits, with no terminator and the length field updated. The leading `9` is required by MRE. If the file has no `0x12` tag, `vxpsign.py` refuses it and `vxp-dev-sign` writes a file without an IMSI tag. The patcher library can add the tag (with a warning; this has not been tried on a phone), but the web page refuses such a file as well. A file with neither tag is refused.

Everything else is kept byte for byte: the payload, all other tags (including the key ID index `0x03`), the signature and the envelope. The result is parsed again and compared with the input before it is returned.

The open-source MRE build scripts write a trailing NUL after the IMSI string, while the open-source signing tools (`vxp-dev-sign`, `vxpsign.py`) write none. This patcher follows the signing tools, and neither form has been tried on a handset by this project.

The two signing tools do not give the same file on every input. On 18 test layouts with two IMSIs each, `vxpsign.py` produced the same bytes as this patcher every time, while `vxp-dev-sign` differed in 24 of the 36 cases. Its source shows three causes: it does not add the `9` to an IMSI that already starts with `9`; it skips tags of length zero; and after replacing the IMSI tag it moves on by the old length, so when the new IMSI has a different length the tags after it can be read at the wrong offsets and left unpatched (tag `0x02`, for example). On the seven real packages tried, `vxp-dev-sign` matched this patcher except for IMSIs that start with `9`.

IMSI input is 14 or 15 digits. A 16-digit value that already starts with `9` is used as it is. A 14- or 15-digit value always gets the `9` in front, even when the IMSI itself starts with `9`: `vxpsign.py` does the same, while `vxp-dev-sign` leaves such an IMSI without the extra `9`. The [Mobile Universe page on MediaTek MRE](https://mobileuniverse.miraheze.org/wiki/MediaTek_MRE) describes the prefix as `9` plus a 15-digit IMSI and says the phone checks the SIM in slot 1, or in slot 2 when slot 1 is empty. For a 14-digit IMSI both signing tools add the `9` as well (`vxp-dev-sign` unless the IMSI starts with `9`), but nothing confirms that a phone accepts the result.

The tag ids are listed in the public [MRE tag-format reference](https://lpcwiki.miraheze.org/wiki/MediaTek_MRE/Tag_format). An attachment that describes 1-byte ids and 2-byte lengths was considered earlier and not used; the 4-byte framing here matches the build tools and signers.

## Comparing with vxpatch.luxferre.top

[vxpatch.luxferre.top](https://vxpatch.luxferre.top/) patches in the browser, while this app patches on the server. Its "Read IMSI" button is not implemented here. The site's script was not available when this was written, so this patcher follows the two-tag rule of the open-source signers rather than the site's own code. Because those two signers disagree on some inputs (see Technical Details), matching one of them does not prove a match with the site.

To check that both give the same file, patch one original on the site and with this app using the same IMSI, then run:

```bash
python tools/compare_reference.py original.vxp site-patched.vxp YOUR_IMSI
```

It reports `Identical` or lists the tags that differ.

## License

MIT License - Free to use and modify
