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

### Late evidence preflight (local, read-only)

The Sunday cutoff is the target for publishing whatever the review supports,
not a change to the seven-day source window. The current editorial-only
publication path still accepts only decisions against its unchanged frozen
artifact. Do not send a late preview to that path as if it were an accepted
source artifact.

`scripts/dot_late_evidence_preview.py` is a separate preflight. Supply authenticated
GitHub API run metadata, jobs for the exact Pages attempt, artifact listings for
the exact runs, and their supported connector ZIP bytes. It checks the exact
archived Pages proof against successful verification steps and served bytes, then
rehearses the existing interim from its original collection archive. It takes
a JSON map of reviewed primary identity/date proofs and an explicit JSON array
of still-unresolved candidate IDs. The first local slice limits new body fetches
to exact original arXiv HTML pages and does not follow redirects. The scope is
at most twenty distinct unresolved candidates; no second body attempt or change
to established evidence is allowed. Feed coverage, the anchor, frozen paper
metadata, prior decisions and prior picks remain unchanged. Output is a new
directory outside the checkout, with a separately typed unpublished preview
receipt, unchanged checkpoint bytes, and review inputs. It is not a deployment
artifact, late final, or authorization to amend the ordinary owner record.

A production follow-up needs an authenticated hosted producer and an explicitly
reviewed cross-bundle continuation request, not an override of the editorial-only
guard. It must preserve exact successful source-run and live Pages lineage,
verify original window/checkpoint/candidate continuity, preserve unchanged
decisions, and accept only audited changed-input reviews. Test missing results,
superseded receipts, tampering, repeated retries, ordinary pending requests and
unchanged newer homepage bytes before approving any production merge. The full
edition still requires complete source coverage and decisions; no final promotion
or seen-state write is enabled here.

### Late-evidence consumer rehearsal (draft, no deployment authority)

`scripts/dot_late_evidence_handoff.py` binds the exact previous interim,
source request/run/artifact, immutable results, and raw capture checkpoint.
The consumer replays the requested bounded body/proof delta without network
I/O before allowing explicit completed decisions on staged IDs. Previously
completed decisions, previous picks and the original edition window are
unchanged. The resulting projection is still marked incomplete; it is not
a replacement for the final validator or an ordinary source artifact.

Before enabling any hosted path, bind the producer to its successful exact
workflow, request commit, attempt and verified immutable artifact bytes.
Independently authenticate the current served receipt and reject a concurrent
publication or ownership reservation. Keep captured body material inside
the bounded artifact, not in git. Render with the existing strict build and
check expected receipt hashes for the edition and archive and preservation
of a newer homepage. Verify exact served bytes before acknowledging. Neither
the existing same-artifact retry nor Pages accepts this rehearsal packet.

On the December 6–13 source archive and the 575-review verified Pages baseline,
replay of one original body captured after cutoff produced a **local rehearsal**
with 576 reviews and nine picks. This was not a hosted test, publication,
or final edition. The public baseline was not changed by this rehearsal.
