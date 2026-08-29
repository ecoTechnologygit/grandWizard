# Decision log

Append-only, one line each: `T<id> — <decision> — <why>`.

T1 — Use a Python standard-library backend foundation — keeps the first private clipper scaffold runnable and testable without dependency installation or external credentials.
T2 — Use one typed RuntimeSettings shared by local and Firebase routes — prevents auth/config drift while keeping secrets out of health and serialization paths.
