## Severity Legend

- **P0**: Blocker, must fix before merge
- **P1**: High, fix or explicitly track before merge
- **P2**: Medium, fix in this PR or a quick follow-up
- **P3**: Low, optional cleanup

Keep all four sections. Replace example rows, order findings P0 to P3, and write "None." if empty. Scope is `This PR` for changes introduced here or `Existing feature` for pre-existing behavior.

## 1. Functional

Check correctness, changelog coverage, security, privacy (UU PDP: raw video stays in the store, no face recognition, personal data stays in the approved hosting region), performance, and tests.

| Severity | Scope | File | Finding | Fix |
|----------|-------|------|---------|-----|
| P1 | This PR | `path:line` | ... | ... |

## 2. Clean Code

Follow `AGENTS.md`, including [the TypeScript rules](../docs/conventions/typescript.md) for new and touched `.ts`/`.tsx` files and the logging and error policy; use clean code best practices where no repo rule applies.

| Severity | Scope | File | Finding | Fix |
|----------|-------|------|---------|-----|
| P3 | Existing feature | `path:line` | ... | ... |

## 3. Feature Suggestions

Non-blocking ideas for UX, accessibility, and feature gaps.

| Scope | Suggestion | Why |
|-------|------------|-----|
| This PR | ... | ... |

## 4. Confirmation

List each change, its intent, and its risk / impact. Check only confirmed changes; leave unintended changes or unresolved risks unchecked.

- [x] 1. `path:line`: ...; Intent: ...; Risk / impact: ...
- [x] 2. `path:line`: ...; Intent: ...; Risk / impact: ...
- [x] 3. `path:line`: ...; Intent: ...; Risk / impact: ...
