# Chrome Web Store Listing Checklist

## Draft title

ICM Segment Highlighter

## Short summary

Displays Indian Classical Music concert sections and tempo jumps directly on the YouTube player timeline.

## Detailed description

ICM Segment Highlighter identifies and displays recognizable sections of Indian Classical Music performances on YouTube:

- **Alap**: the introductory, melodic section
- **Bandish**: the composed, lyrical section
- **Solo Percussion**: Tabla or percussion-led passages
- **Solo Instrument**: sections featuring a melodic instrument
- **2x Tempo Jump**: sustained percussion tempo increases

Bookmarks appear as a dedicated, color-coded track above the YouTube progress bar. Click a bookmark to jump directly to that section. The extension sends only the YouTube video ID and, when processing is needed, the YouTube watch URL to the configured backend API. Retrieved bookmark data is cached locally with `chrome.storage.local`.

## Before upload

- Replace `http://localhost:8000` in `extension/background.js`.
- Replace `http://localhost:8000/*` and `http://127.0.0.1:8000/*` in `extension/manifest.json` host permissions with the production HTTPS API origin, for example `https://api.example.com/*`.
- Add the deployed privacy-policy URL to the Chrome Web Store listing.
- Upload screenshots and all three icons included in `extension/icons/`.

## Package for upload

Run this command from the project root on Windows PowerShell:

```powershell
Compress-Archive -Path ".\extension\*" -DestinationPath ".\icm-segment-highlighter.zip" -Force
```

The archive must contain `manifest.json`, `background.js`, `content.js`, `styles.css`, and the `icons/` directory at the archive root. Do not include `STORE_LISTING.md`, the repository root, the backend, virtual environments, or media files.

To create the ZIP with only the folder contents, use:

```powershell
cd .\extension
Compress-Archive -Path * -DestinationPath "..\icm-segment-highlighter.zip" -Force
```
