# T8 Decision

Use a narrow clamp at the OpenAI Whisper adapter boundary, after preserving the existing OpenAI request payload and batch iteration behavior.

- Timestamp conversion still starts with the existing batch-start offset math: OpenAI segment seconds are converted to source-relative milliseconds by adding `batch.source_range.start_ms`.
- If the converted start is slightly before the batch start, clamp it to `batch.source_range.start_ms`; if the converted end is slightly beyond the batch end, clamp it to `batch.source_range.end_ms`.
- The clamp is capped at 250 ms to cover encoder/model boundary rounding without masking real media batching or offset bugs.
- After clamping, non-positive segment duration and any remaining containment failure raise the same safe boundary error instead of persisting invalid timestamps.

Alternatives rejected:
- Expanding persisted batch/source ranges would violate the strict transcript/source timestamp invariant.
- Dropping escaped segments would hide production data errors and could silently corrupt the transcript.
- Unlimited clamping would mask genuine offset or batching defects.
