# Decision

Use a small Python standard-library backend foundation instead of introducing a framework or external dependency stack in the first scaffold.

## Why
- The task requires the repo to be runnable and testable without OpenAI, Firebase, or media-processing credentials; standard-library Python keeps local startup deterministic on the assigned workstation.
- Typed dataclasses, enums, and protocols establish the core contracts now without binding future media/OpenAI/Firebase implementations to a speculative framework.
- The pipeline is direct and stateful at the job boundary, matching the vision's need for clear, retryable production job stages.
- Platform text generation is driven by `PlatformTextConfig` in a registry so a new destination can be added by configuration/prompt description without changing the pipeline contract.

## Tradeoffs
- The HTTP surface is intentionally minimal (`/health`, `/jobs/sample`) because the acceptance criteria are foundation and local smoke behavior, not a full upload API.
- Local media/transcription/narration/text adapters are deterministic development adapters. Real Firebase and OpenAI paths are represented as injected-client boundary adapters, not wired as silent fallbacks.
- Asset bytes are kept in memory for local development tests; durable local disk storage can be added when real upload/download flows need it.

## Alternatives rejected
- FastAPI or another web framework: useful later, but unnecessary dependency installation for this foundation.
- A TypeScript service: viable, but would require a package manager/toolchain before any domain behavior could run in this empty repo.
- Prose-only contracts: rejected because the card explicitly requires real typed code and deterministic tests.
