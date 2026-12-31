# LM-015 · Opt-in maintenance collection

The catalog continues to serve ordinary search and installation. This optional reader exports candidates for isolated, read-only checks. The initial collection is empty. Inclusion requires explicit owner consent, a license review and an independently reproducible fixture. A candidate has no public health or maintenance badge.

## Run locally

Use a checkout containing the index header, its shards and the referenced manifests. Run from the repository root.

```sh
python -B scripts/maintained_overlay.py check
python -B scripts/maintained_overlay.py export
python -B -m unittest discover -s scripts -p test_maintained_overlay.py -v
python -B -m unittest discover -s scripts -v
```

The reader uses the standard library and `catalog_index.load`. The broader tests also need `httpx` and `pyyaml`. Tests use synthetic manifests in temporary trees and compare checksums of the header, shards and manifests across each read. No catalog package is fetched, installed or executed.

| Command | Outcome |
| --- | --- |
| `check` | Exit 0 for a valid collection including an empty one. Exit 1 for any unresolved enrollment. |
| `export` | Emit a complete JSON snapshot with eligible release records, zero to five selected keys and rejected entry offsets. A missing or replaced release drops out of eligibility immediately. |
| Either | Exit 2 on invalid metadata, a malformed demand snapshot, missing index or unreadable shard. Do not treat that failure as a successful refresh. |

## Enrollment review

Edit only `curation/maintained.v1.json` in a reviewed change. Use schema version 1 and an array named `entries`. Each object requires the following fields. Extra fields and duplicate JSON members fail validation. The test method `Overlay.add_release` constructs a complete synthetic example.

| Field | Rule |
| --- | --- |
| `publisher`, `product_id` | Match the exact namespaced server name from manifest provenance or its canonical name. Display names alone are insufficient. |
| `version`, `transport` | Match a specific indexed MCP release and manifest. Use `stdio`, `sse` or `streamable-http`. |
| `artifact_digest` | Use `sha256:` followed by 64 lowercase hex characters. Require a matching digest on the row, manifest or exact-version package with `fileSha256`. All available pins must agree. |
| `manifest_path`, `manifest_digest` | Pin one active server path and its stable metadata hash. The helper `manifest_digest` follows the v3 canonical JSON rules and ignores only sync timestamps. A metadata hash alone cannot identify package bytes. |
| `permission`, `permission_ref` | Use `granted`, `paused` or `withdrawn` with an opaque `consent:<id>`. Set the state to paused or withdrawn to stop future selections. |
| `license_review_ref`, `maintainer` | Use an opaque `approved:<id>` and a public handle or team. Keep contact details, owner records and license documents private. |
| `fixture_id`, `support_scope` | Pin a reviewed fixture as `name@sha256:<64 hex digits>`. The only allowed scope is `read-only-health`. |
| `expires_at` | Exclusive UTC deadline in `YYYY-MM-DDTHH:MM:SSZ` form. |

The reader verifies the structure and catalog bindings. A human reviewer must verify the referenced permission, license decision and repeatability of the fixture. The worker must check the actual artifact bytes, consent, budget and isolation again at execution. A replaced artifact needs a new review. Never copy permission automatically to a new release.

## Selection and handoff

Optionally supply `--demand FILE` with a trusted aggregate JSON snapshot. Keep it outside the repository. Provide UTC `observed_at`, `expires_at` and a `rows` array. Each row has the five release fields `publisher`, `product_id`, `version`, `transport`, `artifact_digest`, plus nonnegative integer `requests` and `cost_mxu` and boolean `coverage_gap`. No queries, identities or raw traces belong here.

Only eligible keys with positive observations compete. Sort by request count descending, gaps first on ties, cost ascending, then exact key. Take at most one release per publisher and product, up to five. Without observed demand, `selected` is empty.

- **LM-016** should attach the source revision and atomically replace the previous eligible set from each successful snapshot. Never append indefinitely. Preserve ordinary catalog records. An unreadable snapshot must stop new scheduling and suppress fresh claims until reconciliation.
- **LM-014** should check the current selection, consent and demand deadlines, then join an independently accepted, publication-approved LM-010 verdict by exact release key and fixture. Expired, mismatched and withdrawn evidence cannot support a maintained claim. The [LM-001 calibration](https://github.com/agent-matrix/matrix-os/pull/15) is never publishable. The join in the test suite is a consumer double.
- **Operators** must re-read the latest permission before queued work, require separate authorization and limit the pilot to one isolated tool call. Roll back by stopping the reader and clearing its derived selections. Keep the existing index, manifests and discovery path intact.
