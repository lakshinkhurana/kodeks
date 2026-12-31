# Graph snapshot storage and rollout

The graph index stores each build in a new immutable generation. MongoDB collections `sot_symbols`, `sot_edges`, and `sot_regions` contain the facts, `sot_snapshots` records whether the build is ready, and `sot_active` selects the dashboard generation. The active pointer and exact-revision graph lookups use primary reads. Fact batches and the ready marker use majority writes.

A writer reserves its publication epoch before downloading or parsing. It can publish only after all batches have finished, the revision is ready, the optional branch-head check passes, and MongoDB still sees that epoch as the newest unpublished epoch. Git SHAs cannot be ordered. A push publisher must supply the default-branch check, and an index built for a historical PR base can use `activate=False` to publish an exact-revision cache entry without touching the dashboard. MongoDB transactions are unnecessary. If a newer writer fails, the preceding active snapshot remains available until another valid activation. The GitHub branch check and MongoDB update cannot be made atomic across services.

Review retrieval pins an exact revision and generation before traversing it. The dashboard pins the authorized active generation before reading nodes and edges. Readers keep the complete pinned generation when another writer publishes. A legacy dashboard snapshot is accepted only with the existing repository identity checks, and it still rechecks its marker after reading.

## Deployment and rollback

1. Verify that the database identity can create the new collections and indexes. Start the new app revision through the normal release process. No rewrite or production migration of old graph records is required.
2. Verify exact-revision reviews and a dashboard graph on a test installation using the supported indexing path. Confirm the active pointer refers to a ready revision and ordinary readiness checks still pass. Existing repositories can continue serving their legacy graph until a valid activation.
3. If rollback is needed, restore the prior app revision. Legacy facts and markers remain in separate collections and can still be read by the prior revision. If the legacy snapshot is old, regenerate it through that revision's normal indexing path. Authentication, review job and review finding collections are independent of the graph schema.

Do not delete ready generations or their facts while readers may still reference them. This implementation retains them for exact revision reuse. Monitor storage growth before introducing an explicit retention policy.

A crash or failed batch may leave a manifest with state `building`. A failed cleanup may leave a manifest with state `abandoned`. No reader can select either state. With indexing stopped, the bounded `SourceOfTruthStore.purge_stale_staging` operation can discard those records and each generation's facts. It claims the generation before deletion and skips any generation already marked ready. Choose a cutoff that excludes recent work. No cleanup runs on an ordinary application request.
