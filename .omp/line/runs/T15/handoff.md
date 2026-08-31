# T15 handoff

- `FullTextOutputArtifact.download_url` is nullable and serialized as `download_url`; missing legacy values decode to `None`.
- Backend code should keep using `uri` for storage identity and only use `download_url` for owner-visible browser actions.
- Text sidecar URLs must come from `AssetStore.download_url` through `_asset_download_url`; URL generation failures are non-fatal.
- Deterministic local text generation now stores the JSON sidecar bytes in `LocalAssetStore` and uses the returned `local://assets/...` URI.
- The web transcript/summary card intentionally never falls back to `full_text_output.uri` for downloads.
