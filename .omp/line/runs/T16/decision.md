# Decision

Implemented the iOS client as a small native Swift codebase under `clients/ios`, with the reusable workflow in a Swift Package target (`GrandWizardClient`) and a minimal SwiftUI app target (`GrandWizard.xcodeproj`) for simulator/device/TestFlight builds once signing and the iOS platform are supplied outside this task.

## Chosen approach
- Kept the backend contract fixed and mirrored the web console ordering: access pass/configuration, `POST /uploads`, direct storage upload from file, `POST /jobs`, repeated `POST /jobs/{job_id}/advance`, then `GET /jobs/{job_id}/result?owner_id=<owner-id>`.
- Put bearer credentials only on backend JSON requests. The direct upload path builds a fresh request from returned storage method/header instructions and streams `URLSession.upload(for:fromFile:)` from the local file URL.
- Modeled failures with explicit stages (`auth`, `metadata`, `upload-session`, `direct-upload`, `job-create`, `job-process`, `delivery-fetch`, `malformed-response`, `timeout`, `network`) and generic safe text for auth/storage boundaries so owner tokens and signed upload URLs are not surfaced.
- Used Keychain for token persistence, UserDefaults only for non-secret backend URL/owner id, AVFoundation/UTType for metadata, SwiftUI `fileImporter` and `PhotosPicker` for system selection, and no Firebase client SDK.
- Added deterministic Swift tests around the transport seam instead of depending on live storage or the backend for client-contract behavior; added one focused backend route fixture to prove the same upload/session/job/result contract remains available to the iOS workflow.

## Alternatives rejected
- Backend/API redesign: rejected because the card requires the current upload/job/result contract.
- Firebase client SDK or hard-coded storage method: rejected because storage authentication and method/headers are owned by the upload-session response.
- Loading selected videos into memory for tests/UI convenience: rejected because the client must handle owner videos as files and stream them.
- Public auth/account abstractions: rejected as out of scope for the one-owner TestFlight client.

## Verification notes
- `swift test` in `clients/ios` passed 11 client tests.
- Focused backend contract unittest command passed 3 route tests.
- `xcodebuild -project GrandWizard.xcodeproj -list` succeeded; iOS build execution is documented in `simulator-smoke.md` as blocked by the workstation missing the iOS 26.2 platform.
