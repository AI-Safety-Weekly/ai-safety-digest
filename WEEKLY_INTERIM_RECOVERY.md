# Weekly interim publication and recovery

This branch implements an artifact- and result-validated **preview**, not a live
deployment. The final gate still rejects missing primary sources and unresolved
decisions. The existing October bulletin is kept intact.

## Release contract

- Every Sunday publishes either a verified final edition or a clearly marked
  interim at the same stable per-week URL. An interim can be a status page if
  nothing is yet verified; it must never list an unreviewed work. Missing
  sources and unresolved candidates are separate counts.
- The homepage should link the current interim above the latest complete edition.
  A late correction to an older week updates its URL and archive entry without
  displacing the current issue. Full-edition state and last-seen data do not
  advance on an interim.
- An unfinished week needs its own durable continuation fence and next retry time,
  separate from the new Sunday's ownership. A scheduled coordinator should claim
  eligible continuations through CAS, resume failed/missing checkpoint parts
  only, and preserve completed decisions whose input and required evidence
  remain unchanged. Honor Retry-After and bounded exponential backoff. For a
  permanent denial or integrity error, freeze that operation and hand off
  diagnosis with exact IDs; never churn requests or silently drop a source.
- Retain the original UTC anchor and seven-day window across retries. Do not
  reuse artifacts past expiration or silently extend a terminal legacy lease.
  Bind continuation to verified immutable public data and receipts; ensure a
  newer week's state cannot be overwritten by older work.
- Serialize Pages writes using the existing publication concurrency group,
  compare-and-swap the exact branch and publish an expected receipt that binds
  live homepage, edition and coverage file hashes. Verify output after each
  deploy. A failed Pages step retries only that same eligible deployment.
- The monitor hands new actionable failures to Dot for diagnosis; a matching
  live receipt or a concrete blocker closes the diagnostic loop. Alerts should
  distinguish source, review, build and deploy problems and deduplicate repeats.

## Draft evidence checks

`scripts/dot_interim_receipt.py` prepares a separately typed interim receipt
and compares served homepage, edition, coverage, and interim archive bytes to the independently
obtained expected receipt for the exact committed content. The interim receipt
binds the frozen bundle and reviewed results separately from the content commit.
It does not overwrite the final receipt or allow a final to be acknowledged.
If updating the homepage for a current interim, the live monitor must verify
the active interim deployment receipt; the older final receipt is historical
evidence for that earlier snapshot, not proof about the changed homepage.
The receipt checks the archive points to the stable edition URL. For an older
edition, it requires an independently verified hash of the current homepage and
rejects changed homepage bytes. This is a draft build/receipt check, not a live
writer or authorization to retry a deployment.

## Remaining integration before production

Implement and test the persisted per-week continuation fence, artifact lifetime
strategy, and same-URL promotion, and connect the interim builder to the hosted
artifact/request checks and live receipt verification. Exercise one scenario
with an incomplete source, an editorial stall, a same-job deployment retry, and
overlapping weeks before activating. Do not merge a preview as if it implemented
the scheduler or production deployment.

### Shadow retry ledger (no scheduler or writer)

`dot_retry_ledger` adds separately serializable per-week retry transitions.
The planner revalidates the frozen bundle and checkpoint for each reservation.
The stored intent fixes the exact base tree lineage, input hashes, source, and
revision; the attempt backoff is included in the same row. Tests cover recovery
before request creation, delayed run visibility, and W40/W41 identity isolation.

The future coordinator must CAS the reservation, then commit the immutable
request with its fenced intent and bind only the observed request commit. On uncertain sends it must
find the existing request in Git history before trying another operation. A
different commit cannot replace an already bound request. Clear the reservation
only on exact terminal evidence fetched by the coordinator (rather than a user-
provided outcome). The terminal record is not a source-completion claim. This
does not yet exercise actual GitHub CAS, source dispatch, archival retention,
same-URL promotion, or Pages recovery.

### Editorial-only continuation (shadow transition)

A completed collection has no source requests to retry. The separate editorial
transition binds a bounded set of unresolved IDs to the exact bundle, source
checkpoint, decision set and revision. It only accepts a hash-verified
immutable shard, preserves every earlier reviewed decision, and runs the same
frozen input and listing evidence validators. It does not dispatch collection,
move ownership, or publish. The coordinator still has to persist the fence and
commit its acknowledgment through CAS, then run the hosted acceptance scenario.

### Hosted W49 rehearsal (read-only)

The repair-branch-only workflow downloads the exact successful frozen W49
Actions archive, checks its ID and ZIP digest, binds the source receipt to the
archived request, reconstructs the saved editorial advance, and runs a strict
site build. It uploads that site and its rehearsal hashes as a nonpublication
artifact. It has no Pages permission and changes no ownership, branch, website,
or seen state. This exercises the validation leg, not deployment or ongoing
continuation. The frozen W49 rehearsal is intentionally dated; a production
coordinator must derive these inputs from each week's durable state.

### Existing Pages path

The existing design publisher, serialized with final publication, can now
validate a new archived weekly overlay against the original successful
GitHub source run, its archive bytes, and the exact frozen result manifest.
It builds, deploys and verifies an interim receipt alongside the unchanged
last-full-edition evidence. An older overlay must preserve the independently
read newer homepage. A final build retains other interims and renders the
final document in preference to an interim at the same route. The overlay
staging is separate from the final publisher's committed docs and seen state.
The first overlay is the Dec. 6 reviewed-only interim (nine verified picks).
This does not itself schedule collection or editorial continuation.

### Editorial-only retry entry point (same frozen artifact)

The cloud editorial worker can use `scripts/dot_resume_editorial.py` to prepare
an incremental update to an existing interim. No paid model is called. This
entry point does not start a worker, contact GitHub, or have a publish flag.

1. Read main, the ordinary publisher fence, GitHub Actions jobs, and the live
   expected receipt. Only act while final publishing is inactive, the deployed
   interim agrees with the pinned base, and no Pages writer is still active.
   Select at most 50 unresolved IDs from the exact frozen result set. Run
   `reserve` with the observed revision, the candidate IDs as a JSON array,
   the exact hosted ZIP and authenticated metadata. Persist the immutable
   reservation using a branch CAS (no deploy-triggering file in that commit).
   If another writer changes the base, re-read rather than reusing a stale
   reservation or overwriting the other's result.
2. Review only the reserved IDs. Record exact frozen excerpts and keep any
   unresolved IDs pending. If an item needs a new primary proof or deep read,
   do not pretend this unchanged-artifact path can verify it. Run `stage`
   with the retained reservation and the verified completed decisions. It
   writes immutable changed shards, a manifest reusing unchanged shards, and
   the proof for a subsequent rehearsal. This is data preparation only.
3. Run `dot_interim_rehearsal.py` with the produced proof, view the strict
   preview, and account for every ID. Re-read ownership, exact same edition base,
   outstanding jobs, and current live receipt before a single non-forced CAS
   of the proof files and updated `weekly-interims/<week>.json`. The Pages
   publisher reconstructs the result against the previous edition and rejects
   a replacement bundle, stale starting manifest, edited completed decision,
   or an unverified result. Verify the actual build/deploy and independently
   hash the live output before recording the update as successful.
4. A passed rehearsal or a source retry ledger is not a running scheduler.
   Before enabling the existing publisher to take recovery wakes, exercise
   interrupted review, state retained across invocations, a competing writer,
   and same-URL updates with a newer homepage present. Finish only verified
   work, bound retries and escalate persistent blockers. Do not install a
   second publisher or use an expired ordinary final fence. A new artifact
   after a source retry or re-enrichment and promotion to a strict final are
   separate paths; this editorial-only gate does not authorize either.

### Resuming editorial work that needs late evidence

A late request is distinct from the ordinary Sunday owner and from an
editorial-only retry of the identical source artifact. It may use the same
original seven-day research window after the initial release deadline. A
confirmed interim must already exist. This route neither publishes a final
nor changes state.db, the source policy, or ordinary ownership.

1. Re-read main, verify writer state, and authenticate the exact deployed
   Pages receipt for the current interim. Commit **only** a new
   `dot-late-requests/<id>.json` with schema version 1, `edition`,
   `base_commit` (its exact parent), `pages_run_id`, `pages_artifact_id`,
   exact `primary_reviews` and explicit `deep_read_ids`. In this version,
   new body fetches are limited to original arXiv v1; other source coverage
   and checkpoints stay unchanged. Pending or active ordinary work blocks.
2. Verify the successful exact `dot-late-evidence.yml` main push run and
   attempt. Verify its sole named artifact ID, metadata SHA-256 and byte
   SHA-256. Use its new bundle and editorial template; review only staged
   items, preserving prior decisions. Do not add raw body files to Git.
3. Store hash-checked results via the existing manifest and shard format in
   `dot-inputs`. Store a separate immutable proof
   `{"late_evidence": {"run_id": ..., "artifact_id": ..., "attempt": ...,
   "request_commit": ..., "request_path": ..., "archive_sha256": ...},
   "results": {"manifest": {"path": ..., "sha256": ...}}}`.
   After readback and a new writer/HEAD check, atomically advance only the
   edition's `weekly-interims` pointer and projection. The Pages build
   independently downloads the exact artifact and replays the transition.
4. Reconcile the exact publish run and both live-byte verification steps, and
   compare independently served receipts and rendered outputs. A green
   producer or a committed projection is not publication. Repeat from the
   newest verified interim only while its archived originals and receipts
   remain available. If a referenced artifact expires, stop rather than
   recreating evidence or weakening the provenance contract.

This is a workflow path, not a promise that a scheduler created a request
or an editor reviewed it. Existing same-artifact retry checks are unchanged.

### Reviewed late-final promotion (separate from ordinary ownership)

The ordinary W52-style terminal `failed` record is a historical deadline miss,
not a permission to restart it. The narrow late-final workflow accepts only the
latest ordinary edition, still terminal failed with no pending request, after
its original Sunday 18:00 UTC deadline and before any newer edition claims the
ordinary fence. Its verified live interim must account for every candidate,
all required source parts must be complete, and the exact existing production
validation gates must pass. An interim with any remaining hold is **not** eligible.
This route cannot recover an older edition after newer publication or enrollment,
change source coverage, fetch more evidence, reclassify work, or bypass the
ordinary review contract. It does not change the ordinary owner or deadline.

Before starting, verify all writer/run states, the exact live interim receipt,
archived source/result lineage and current main. Only the existing coordinator
may CAS-append one immutable `dot-late-final-requests/<id>.json` file; no other
file may change in that commit. The schema is:

```json
{
  "schema_version": 1,
  "run_id": "w52-late-final-unique",
  "mode": "validate",
  "edition": "2026-W52",
  "base_commit": "EXACT_CURRENT_MAIN_SHA",
  "pages_run_id": 1,
  "pages_artifact_id": 2
}
```

The shown artifact IDs are placeholders; use the actual successful design Pages
run and receipt artifact that produced the current exact interim. First submit
`mode=validate`. The hosted workflow authenticates the live Pages receipt and
replays the complete immutable source/late-evidence chain, binds it to the failed
ordinary source capture, checks unchanged frozen provenance and logical state,
and runs the identical strict publication validator/build. Inspect the exact
validation artifact and rendered final homepage, complete edition and coverage,
not just the green run. Never submit a publication request while any validation,
publication, source or Pages writer is queued or running. Re-read all state and
create a separate one-file request of `mode=publish` on the latest current main
only when the exact interim, data and validation still match. Its workflow
independently repeats validation; publication requires the existing production
and legacy-cutover flags and exact main. All production pushes share `weekly-digest` concurrency with the ordinary, late-evidence and design Pages workflows. Read-only PR contract tests use a separate group and cannot publish. The coordinator checks queued/active runs before a request; the hosted runner does not count its own running job as a competing writer, instead enforcing the shared group and exact main fence.

The existing atomic publisher commits final docs/state and an immutable
`.dot-receipts/<run_id>.json` receipt with `late_final` audit metadata: explicit
`deadline_miss=true`, original anchor/deadline, exact ordinary-state, interim
entry, live receipt, request, bundle and results digests. This does not convert
an on-time failure into an on-time success. The existing final build hides the
old interim overlay at the same stable URL without destroying its evidence.
The deployment job checks that the content commit is the immediate child of
its request commit, the ordinary state is unchanged, all published bytes match
the committed receipt, and main has not moved; then it verifies the actual
served homepage, edition and coverage against the exact expected final receipt.
A synthetic fixture or missing required body-attempt/date/proof is still blocked.
A successful contract/build/content commit alone is never a live final.

After the content commit, there is no authorization for a new request. Retry
only the same publish job before deployment if its exact original interim is
still live and the immediate child commit and full audit match (it reuses the
content commit rather than advancing state twice). Retry the same deploy job
only if that content commit is still current and exact deployed verification
is absent/failed. Treat an enabled gate's unexplained skipped publish/deploy
as a blocker; a validate-only request's skipped writer is expected. If a newer
writer or changed HEAD intervenes, stop rather than recreating or replaying old
state. Independently verify actual final bytes and exact successful deployment
before counting recovery successful. Leave `.dot/active-edition.json` terminal
failed as the historical ordinary deadline miss; a verified late-final receipt
is the separate completion record. All later wakes for that edition check the
final receipt before editorial recovery and no-op if verified. A pending late
final commit is a writer fence: reconcile it before another ordinary claim or
interim update. Once the live final is verified, the next weekly kickoff derives
its new basis and seen-state from the current committed main as usual. It must
not use the earlier failed edition's basis or replay the old interim.

The branch/PR tests exercise real local Git commits and immutable hosted-artifact
fixtures, strict rendering, unchanged state on failed validation, stale/racing
main/ownership, and idempotent same-commit recovery. Actual hosted publication is
still a distinct acceptance step; never advertise a live final from the tests.
