# T15 decision

Added `download_url` directly to `FullTextOutputArtifact` as an optional additive field so old persisted jobs decode with `None` and the existing backend `uri` remains intact. Text sidecar URL derivation stays behind the `AssetStore.download_url` boundary via the shared `_asset_download_url` helper, which now treats exceptions, blanks, non-string values, and non-browser schemes as unavailable rather than fatal or linkable.

The deterministic/local generator now persists the same JSON transcript/summary/metadata sidecar bytes through `AssetStore.put_bytes` before constructing the artifact. This aligns local and production behavior and lets local development use the existing `local://` browser-openable policy without inventing a provider URL.

The browser console renders a sidecar download action only from `full_text_output.download_url`, never from `uri`. Unsupported or absent URLs produce a deterministic disabled message while the inline summary/transcript and other download actions remain visible.

Rejected alternatives: constructing Firebase URLs in the generator/web layer would duplicate provider policy outside `AssetStore`; falling back to `uri` in the console would risk presenting `gs://`/internal storage as a browser action; adding a new artifact endpoint or caption formats is outside the task scope and would change the privacy/API boundary.
