# Handoff

- iOS code lives in `clients/ios`; `Package.swift` builds/tests the `GrandWizardClient` workflow library on macOS, and `GrandWizard.xcodeproj` defines the iOS `GrandWizard` app target/scheme.
- Configure TestFlight builds externally with signing plus optional `GW_BACKEND_URL` and `GW_OWNER_ID`; token entry/import remains owner-local and Keychain-backed.
- Direct uploads intentionally use only the returned storage method/headers and `URLSession.upload(for:fromFile:)`; do not add bearer or JSON headers there.
- The client advances the existing `/jobs/{job_id}/advance` contract until `delivered` or `failed`; no background worker/client job API was introduced.
- Result links are rendered only from returned `download_url` fields; source video shows `unavailable_reason` when no source URL is returned.
- The current workstation cannot run iOS simulator builds because the iOS 26.2 platform is not installed; see `simulator-smoke.md` for the exact command/result and manual smoke checklist.
