# 3. Update manifests by installation format

Status: accepted

Source and compiled portable installations share a runtime profile and have incompatible application payloads. A shared manifest let one published format offer an update to the other, which then failed at install time.

Publish `version-source.json` and `version-compiled.json` with explicit `channel` values. Choose the feed by the installed executable and require the manifest channel to match before staging. Verify the extracted payload format again when applying the update.

Use GitHub Releases over HTTPS by default. An explicit mirror setting can enable fallback, and explicit feed URLs replace the built-in list. A checksum verifies the downloaded bytes against the manifest. The configured feed provides the manifest's trust.
