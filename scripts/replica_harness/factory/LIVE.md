# Pinned copies of the live cf_factory

Upgrade tests start from the factory that is live on mainnet, so they deploy a byte-identical copy
of its source. Never edit these files: add a new copy when the live factory changes.

| File | Live on `zacwj-hqaaa-aaaap-an6ya-cai` | Module hash (`DFX_VERSION=0.24.3 dfx build`) | Used by |
|---|---|---|---|
| `live_main.mo` | until 2026-11-28 (before ICP pay-in) | not recorded | `test_an_owner_pays_the_factory_in_icp.py` |
| `live_main_2026_11_28.mo` | since 2026-11-28 (ICP pay-in), checked 2026-12-02 | `806f6950e4edd2c11e345e689ae4fcf32d00a185d669feb07a7ff550bd0d1dde` | `test_a_project_holds_more_than_one_canister.py` |
