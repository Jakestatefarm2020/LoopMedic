## What this changes

<!-- One or two sentences. Link the issue: Fixes #123 -->

## Why

## Safety check

- [ ] Could this cause a **missed** power-off? If yes, explain why it's still safe:
- [ ] Could this cause a **false** power-off? If yes, explain why it's still safe:
- [ ] Does this weaken any existing trip or guard? If yes, it's documented as a deliberate decision.
- [ ] Hardware access stays read-only (nothing writes fan, pump, GPU or cooler settings).

## Platforms

- [ ] Windows changed
- [ ] Linux changed
- [ ] Only one platform changed, and here's why:

## Testing

- [ ] `windows/tests/run-tests.py` passes
- [ ] `linux/tests/run-tests.py` passes
- [ ] New or updated tests cover this change
- [ ] Tested on real hardware (describe):

## Docs

- [ ] CHANGELOG updated
- [ ] README / ARCHITECTURE.md updated if behavior changed
