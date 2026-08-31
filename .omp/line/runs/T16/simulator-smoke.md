# Simulator/TestFlight smoke

## Automated simulator status in this worktree
- `xcodebuild -project GrandWizard.xcodeproj -list` in `clients/ios` succeeded and found the `GrandWizard` app target/scheme.
- `xcodebuild -project GrandWizard.xcodeproj -scheme GrandWizard -destination generic/platform=iOS build CODE_SIGNING_ALLOWED=NO` could not run because this workstation has Xcode 26.3 but the iOS 26.2 platform is not installed: `Unable to find a destination matching ... generic/platform=iOS`; the only iOS destination was ineligible with `iOS 26.2 is not installed`. This is an environment/platform-install blocker, not a codepath or signing decision.
- Core client workflow coverage was run with `swift test` in `clients/ios`: 11 deterministic tests passed.
- Backend route fixture coverage was run with the focused unittest command recorded in the handoff/decision artifacts: 3 tests passed.

## Manual simulator/TestFlight smoke once an iOS platform is installed
1. Open `clients/ios/GrandWizard.xcodeproj`, select the `GrandWizard` scheme, set signing team/bundle id values, and optionally set `GW_BACKEND_URL` and `GW_OWNER_ID` build settings. If omitted, defaults are `http://127.0.0.1:8000` and `owner-browser`.
2. Install on an iPhone simulator/device. On first launch verify upload is disabled and the Owner access section says the owner token must be imported.
3. Import passes using each owner-supported shape: plain token, `gw:<token>`, a URL with `#gw=<token>`, and a base64url JSON envelope containing token/backend/owner aliases. Relaunch and verify the token-restored Keychain state returns; clear it and verify upload is disabled again.
4. Select a video through Files. Select a Photos video through the Photos picker. Verify filename, `video/*` content type, byte size, and duration are shown; non-video/missing/unreadable choices show a metadata error.
5. Run upload against the configured owner backend. Verify timeline order: upload-session, direct-upload, job-create, job-process states, delivery-fetch. Before job creation, failures should not show a job id.
6. Verify direct storage failure shows `Direct storage upload` with status if known and does not continue to job creation. Verify 401/403 from backend shows the auth stage and never prints the token.
7. For a delivered job, verify the result is fetched from `/jobs/{job_id}/result?owner_id=<owner-id>`, clip asset `download_url` values open as links, transcript/summary and platform captions are visible, and source-video unavailable reason is shown when no source URL is returned.
8. Exercise malformed upload-session response, job-create failure, job-process failed state with failure reason, delivery-fetch failure, network-offline, and timeout boundaries; confirm errors are stage-labeled and omit bearer tokens, raw traces, and signed upload URLs.
