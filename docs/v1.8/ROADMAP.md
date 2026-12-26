# v1.8 work order

Use v1.7.2 as the reference. Its release process can continue independently. This project does not publish anything.

| Stage | Owner and branch | Deliverable | Dependency |
| --- | --- | --- | --- |
| Release check | DeepSeek · read only | GitHub build, release assets and AUR status | Can run alongside design |
| Design | GLM 5.3 · feature/provider-core | DESIGN.md only | Brief |
| Independent review | Mistral Large 4 · review/provider-architecture | Review report referencing the design commit | Design available locally |
| Decision | Codex and maintainer | Resolve blockers and approve the contract | Design and review |
| Core | GLM 5.3 · feature/provider-core | Registry, types, compatibility facade, core tests, design | Approved contract |
| Migration | DeepSeek · feature/provider-migration | Host modules, browser separation, consumers, packaging | Core merged |
| Tests | GLM 5.3 Flash · feature/provider-tests | Black-box regression suite and fixtures | Core merged, can run alongside migration |
| Documentation | GLM 5.3 Flash · feature/provider-documentation | Tested contributor guide and links | Migration and tests merged |
| Audit | Codex · develop/v1.8.0 | Audit report, regression evidence, integration PR readiness | All feature PRs merged |

Design and review are local checkpoints. The design ships with the core PR. The reviewer sends findings in chat and does not edit production code. Existing user-facing behavior remains available throughout. Do not start a later stage from an old copy of the integration branch.

## File ownership

- GLM owns the public facade, contract, registry, explicit registration list and `test_provider_core.py`. Provide working wrappers for all current hosts and a documented handoff for switching implementations. Include any minimal AUR packaging fix needed to keep this first PR installable.
- DeepSeek owns the host adapters, browser code, GUI, CLI and packaging after the core merge. It may change the registration wiring and remove migrated facade internals while preserving the accepted API. No transfer-engine rewrite.
- Flash owns new `test_provider_behavior*.py` scripts and synthetic fixtures. Existing tests remain unchanged. Its documentation branch owns PROVIDER_GUIDE.md and contributor links.
- Keep tests expressed in terms of public behavior so they can be written against the core contract. Merge migration before tests if their assertions need the new implementation. Rerun the combined checks after each merge.

## Review handoff

Each implementer should list the exact base and head commits, changed files, checks run and outcomes, any checks skipped and why, and decisions needing a reviewer. Record defects against a specific file and function. Reproduce against the reference tag when a regression is uncertain. Fix blockers in the owning branch and rerun the relevant checks.
