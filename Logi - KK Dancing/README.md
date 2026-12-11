# Logi - KK Dancing

The project goal is a repeatable physical choreography for two Rally AI Camera Pro units timed to the music.

## Current Status

- On 2026-12-10, both cameras streamed simultaneously over USB. Each camera passed a separate Pan `0 → +2 → 0` test using the other camera to observe the moving head against its fixed base. A later dual-camera recovery left both cameras reporting Pan `0` and Tilt `0`.
- On 2026-12-11, the Codex desktop runtime verified that the [Astra planner](.codex/agents/astra-planner.toml) uses GPT-6.2 Astra at High and that the execution test runs on GPT-6.2 Sol at Medium. The [prompt hook](.codex/hooks.json) was reviewed locally and triggered both routes. The execution test passed an in-memory CSV round trip.
- The prompt hook expects the user-scoped `route-task-models` skill. Review and trust the hook on each machine that uses it.

## Next Action

Frame both cameras' moving heads and fixed bases in one stationary video, preferably at 60 fps. Run one synchronized USB `0 → +2 → 0` test and measure visible start-frame skew and return against the common timeline. Add music after this check passes.

## Open Issues

- Physical start-time skew remains unmeasured. Both cameras' viewing angles can change during a dual move, so mutual footage alone did not yield a reliable common start-time measurement.
- Full choreography and alignment to audible music have not been validated.

## Last Updated

2026-12-11 (Asia/Taipei)
