# Superseded record: 3.80.D D9 from `plan/3.80-tiered-identity`

`D9.json` is the live record of the 3.80.D implementation on the branch
`origin/plan/3.80-tiered-identity` (2026-10-15, commit `25a6c1fb`): a
per-frame escalation to the local tier on four triggers plus an uncertain
band. That implementation is **superseded**. `dev`'s own 3.80.D
(`18d5bf4a` .. `2c017579`, "every frame's question to the local VLM
first", criteria D1-D11) replaced it, and `brain/tiered.py` has been
rewritten since. Nothing here is the shipped behaviour.

What the record says, for the history only:

* D9, live: outcome `found`, 84 steps, 0 cloud calls; 14 frame questions
  and the arrival were answered by the local tier.
* D8, measured on the branch (`6749fe5e`): cloud calls 1,511 -> 67;
  finds 344 -> 343, so the progress half failed.

Rescued from the branch on 2026-11-30, the user's decision; the branch is
being deleted. Plan record: `docs/plans/ros-alignment/3.80-tiered-identity.md`.
