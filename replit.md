# VXP Patcher - Replit Project

## Overview
A server-side VXP patcher web application that patches MediaTek MRE VXP files with IMSI numbers for Nokia feature phones (5310, 225, etc.). Built to work without JavaScript for feature phone compatibility.

## Project Status
- **Created:** November 7, 2025
- **Stack:** Python Flask + HTML (no JavaScript)
- **Deployment Target:** Render (via Dockerfile)

## Recent Changes
- November 7, 2025: Initial project setup and deployment preparation
  - Implemented VXP binary parsing and IMSI patching logic
  - Created Flask web server with file upload handling
  - Built feature-phone-compatible HTML interface
  - Added Dockerfile with dynamic PORT support for Render
  - Fixed critical ELF header parsing bug (e_shentsize/e_shnum offsets)
  - Added render.yaml for one-click Blueprint deployment
  - Configured production timeouts (300s request, 16MB file limit)
  - Verified implementation with architect - production ready
  - Added comprehensive IMSI finding instructions (4 methods)
  - Added privacy warning about IMSI misuse
  - Tested VXP patching with real ELF binary - verified working
  - Created DEPLOY.md with complete deployment instructions

- November 7, 2025: Feature phone compatibility improvements
  - Simplified download flow: direct file download (no session storage, no ZIP files)
  - Added ES5-compatible JavaScript for maximum browser compatibility
  - Added loading indicator with graceful degradation
  - Added client-side validation (file size, IMSI format)
  - Improved error handling and user feedback
  - All features work without JavaScript (progressive enhancement)
  - Verified feature phone compatibility with architect review

## Project Architecture

### File Structure
```
/
├── app.py                 # Flask application with routes
├── vxp_patcher.py        # VXP binary parsing and IMSI patching logic
├── requirements.txt       # Python dependencies
├── Dockerfile            # Container configuration for Render
├── templates/
│   └── index.html        # HTML form (no JavaScript)
└── README.md             # Documentation
```

### Key Components
1. **VXP Patcher Logic** (`vxp_patcher.py`):
   - Parses the VDE10-footer VXP layout and validates the tag table
   - Uses the footer's absolute tag-table offset, not an ELF section-header guess
   - Inserts/updates IMSI tag `0x12` as ASCII `9` + 15 IMSI digits, without a NUL
   - Preserves the payload and clears the signature bytes after modification
   - Rejects malformed or unsupported layouts without returning patched output

2. **Flask Application** (`app.py`):
   - GET /: Serves HTML form
   - POST /patch: Processes VXP upload and returns patched file
   - File size limit: 16MB
   - Server-side processing (no client-side JS)

3. **HTML Interface** (`templates/index.html`):
   - HTML form with progressive enhancement
   - ES5 JavaScript for legacy browser support
   - Client-side validation (optional, works without JS)
   - Loading indicator with graceful degradation
   - IMSI input with validation pattern
   - File upload for .vxp files (16MB limit)
   - Instructions for finding IMSI
   - Feature phone compatible (no ZIP files, minimal JS)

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
- The VDE10 footer stores an absolute offset to the tag table
- The parser accepts the fixed 86-byte VDE10-footer layout and rejects others
- The supplied technical-specification attachment describes a conflicting
  1-byte-ID / 2-byte-length format; do not use its framing for this parser

### IMSI Patching Process
1. Validate the VDE10 trailer and its absolute tag-table offset
2. Parse bounded 32-bit ID/length entries through the zero/zero end entry
3. Update or append tag `0x12` with exactly 16 ASCII bytes (`9` + 15 digits)
4. Normalize the app ID and key ID fields used by this patching format
5. Clear the 64-byte signature block and verify the output can be reparsed

### Security Considerations
- Files processed in memory (no disk storage)
- File size limit enforced (16MB)
- File extension validation (.vxp only)
- IMSI validation (must be 15 digits)

## User Preferences
None specified yet.
