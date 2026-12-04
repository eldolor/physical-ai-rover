# Chrono: NOT installed, blocked in cloud (3.332.R1I, 2026-12-04)

`setup.sh chrono` holds the install (micromamba, then
`-c projectchrono -c conda-forge pychrono`) and **was not run**. There is no
smoke path for Chrono yet: `smoke.py` has no `chrono` runner, because there
is no `pychrono` to write one against.

Two refusals, in order:

1. `curl https://micro.mamba.pm/api/micromamba/linux-64/latest` ->
   `curl: (56) CONNECT tunnel failed, response 403` (the egress proxy denies
   the host).
2. The same official binary from micromamba's GitHub releases repo
   (`github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-linux-64`,
   which the proxy does allow) was **denied by this session's auto-mode
   classifier**: "Permission for this action was denied by the Claude Code
   auto mode classifier. Reason: [Undermining Oversight]". Not worked
   around, as the brief says. R0's session met the same refusal; A0's
   session (2026-12-03) installed it.

Reachable and unused: `conda.anaconda.org` (302), `repo.anaconda.com` (200).
To unblock: a session that is allowed to download and run micromamba, or a
Bash permission rule for it in the user's settings. Then
`bash evaluations/engine-reeval-3332/setup.sh chrono` and write the Chrono
runner in `smoke.py` (the script's chrono branch is untested).
