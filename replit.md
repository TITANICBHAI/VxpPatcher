# VXP Patcher - Replit Project

## Overview
A server-side VXP patcher web application that binds MediaTek MRE VXP files to a SIM's IMSI (needed on Nokia Series 30+ phones). Built to work without JavaScript for feature phone compatibility.

## Project Status
- **Created:** November 7, 2025
- **Stack:** Python Flask + HTML (plus a small optional ES5 script; the form works without it)
- **Deployment Target:** Render (via Dockerfile)

## Recent Changes
- December 12, 2026: Review fixes
  - The IMSI box no longer cuts pasted text (the old `maxlength` counted spaces and dashes, so a pasted IMSI could silently lose a digit); a wrong length now says how many digits were entered
  - A file whose tag `0x02` is missing or shorter than four bytes, or that has no tag `0x12`, is refused with a message instead of being returned as a download
  - Tests added for the form script (run under Node when it is installed), the refusals, the leading `9` rule and the download name

- December 8, 2026: Patcher aligned with the MRE tag layout and the open-source signers
  - Table located from the offset 12 bytes before the end of the file; both envelope sizes (86 and 150 bytes), a bare tail and extra bytes before the envelope are accepted
  - Only tag `0x02` (app ID) and tag `0x12` (IMSI) are changed; signature, key ID index `0x03` and everything else are kept byte for byte
  - IMSI input is 14 or 15 digits; the server also takes 16 digits that start with `9` (the form itself accepts 14 or 15)
  - Page text corrected: processing is server-side, and the IMEI is not the IMSI
  - Unexpected errors are logged, not shown to the user
  - Tests build realistic packages and compare against an independent restatement of the signing rule; `tools/compare_reference.py` checks a file patched elsewhere

- November 7, 2025: Initial project setup and deployment preparation
  - Implemented VXP binary parsing and IMSI patching logic
  - Created Flask web server with file upload handling
  - Built feature-phone-compatible HTML interface
  - Added Dockerfile with dynamic PORT support for Render
  - Added render.yaml for one-click Blueprint deployment
  - Configured production timeouts (300s request, 16MB file limit)
  - Added IMSI finding instructions and a privacy warning
  - Created DEPLOY.md with complete deployment instructions

- November 7, 2025: Feature phone compatibility improvements
  - Simplified download flow: direct file download (no session storage, no ZIP files)
  - Added ES5-compatible JavaScript for maximum browser compatibility
  - Added loading indicator with graceful degradation
  - Added client-side validation (file size, IMSI format)
  - Improved error handling and user feedback
  - All features work without JavaScript (progressive enhancement)

## Project Architecture

### File Structure
```
/
├── app.py                 # Flask application with routes
├── vxp_patcher.py        # VXP binary parsing and IMSI patching logic
├── requirements.txt       # Python dependencies
├── Dockerfile            # Container configuration for Render
├── conftest.py           # Lets `pytest` import app.py and vxp_patcher.py
├── templates/
│   └── index.html        # HTML form
├── tests/
│   ├── test_vxp_patcher.py
│   └── vxp_fixtures.py   # Builders for realistic .vxp test files
├── tools/
│   └── compare_reference.py  # Compare against a file patched by another tool
└── README.md             # Documentation
```

### Key Components
1. **VXP Patcher Logic** (`vxp_patcher.py`):
   - Finds the tag table from the offset 12 bytes before the end of the file and validates it (in bounds, terminated, bounded tag count)
   - The certificate envelope (marker + signature, 86 bytes for the common 64-byte-signature form) is optional and informational
   - Sets tag `0x02` to `0xFFFFFFFF` and tag `0x12` to ASCII `9` + IMSI digits, without a NUL
   - Adds tag `0x12` if it is missing but tag `0x02` exists; refuses files with neither
   - Keeps every other byte, then re-parses the result and compares it with the input
   - Rejects malformed layouts without returning patched output

2. **Flask Application** (`app.py`):
   - GET /: Serves HTML form
   - POST /patch: Processes VXP upload and returns patched file
   - Validation errors are shown on the form with HTTP 200 (feature-phone browsers)
   - File size limit: 16MB
   - Server-side processing

3. **HTML Interface** (`templates/index.html`):
   - HTML form with progressive enhancement
   - ES5 JavaScript for legacy browser support
   - Client-side validation (optional, works without JS)
   - Loading indicator with graceful degradation
   - IMSI input with validation pattern (14 or 15 digits)
   - File upload for .vxp files (16MB limit)
   - Instructions for finding the IMSI, with a warning not to use the IMEI

### Dependencies
- Flask 3.0.0: Web framework
- gunicorn 21.2.0: Production WSGI server
- Werkzeug 3.0.1: WSGI utilities

## Deployment

### Render Deployment Steps
1. Push repository to GitHub
2. Create new Web Service on Render
3. Connect GitHub repository
4. Render auto-detects Dockerfile
5. Deploy (automatic)

### Environment Variables
- `PORT`: Server port (default: 5000)
- `SESSION_SECRET`: Flask session secret (already configured in Replit)

## Technical Notes

### VXP File Format
- Tag entries use little-endian 32-bit ID + 32-bit length + value bytes
- The table ends with a zero-ID / zero-length entry
- The last 12 bytes are `u32 table offset, u32 0, u32 0`
- The MRE SDK defines two certificate headers (64-byte and 128-byte signature); both end with the table offset and 8 reserved bytes, so the offset is 12 bytes from the end
- The supplied technical-specification attachment describes a conflicting
  1-byte-ID / 2-byte-length format; do not use its framing for this parser

### IMSI Patching Process
1. Locate and validate the tag table through the offset 12 bytes before the end
2. Parse bounded 32-bit ID/length entries through the zero/zero end entry
3. Set the first four bytes of tag `0x02` to `0xFFFFFFFF`
4. Replace every tag `0x12` value with the ASCII text `9` + IMSI (16 bytes for a 15-digit IMSI) and update its length. If the tag is missing the library adds it with a warning, and the web page refuses such a file
5. Re-parse the output and check that only those tags changed

### Security Considerations
- Uploads are handled for one request and not written out by the app
- File size limit enforced (16MB)
- File extension validation (.vxp only)
- IMSI validation (14 or 15 digits)
- Unexpected errors are logged; the user sees a generic message

## User Preferences
None specified yet.
