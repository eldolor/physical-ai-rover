# Spec review: twin, control-api (2026-12-02, section 3.313)

Scoped pass: Steps 1-2 on both architecture specs by grep and sampled
reading; Step 3 on the `/battery` and `/mission/status` cells the section
changed (checked in full by 3.313, see its file). Not a full read of the
75 KB twin engineering spec. Everything below not marked otherwise was
established by grep/reading; reading-only claims are UNCONFIRMED.

1. **Summary.** The linter is clean and both architecture specs state no
   tuning numbers or module names as description. The two touched cells
   now match the code after six fixes. No defect found in this scope; the
   rest of the twin ENG (other cells) was not re-verified.
2. **Linter:** 0 errors, 0 warnings.
3. **HOW in architecture specs:** none found. `twin/ARCHITECTURE.md:224`
   "about 3 s" is model latency cited as a measured fact (UNCONFIRMED
   against its source). `:153` "40 px chevron" is a layout rule stated as
   a test's bar; borderline, acceptable as the commitment.
4. **Restatement in engineering specs:** none in scope.
5. **Verification failures:** none remain in the changed cells.
6. **Pair/boundary/duplication:** `/battery`'s ladder keys are described in
   twin ENG (what the page reads) and control-api ENG (what the server
   sends); canonical for the payload is control-api ENG, for page use twin
   ENG. Consistent after 3.313.
7. **Fix list:** (S) re-verify the other large twin ENG cells; (S) both
   specs were re-dated 2026-12-02 though only these cells were re-checked.
8. **Correct:** all `BATTERY_*`, liveness, `LATE_*`, `RETURN_STATES`,
   `PRIOR_QUIET` constants; 502-504/HTML-404 miss rule; brain-side status
   keys (`survey`, `return`, `charge`, `room_prior`, `dock.source`,
   `late_confirmation`); banner CSS; control-api `/battery` payload and
   `BATTERY_REST_S` 0.5.
