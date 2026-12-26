# Marketplace release acceptance

The root composite action is the **compliance** command, not the complete trusted
merge gate. Do not advertise the composite as a replacement for
[the trusted workflow](../.github/workflows/forge-gate.yml). That workflow
separately fetches a PR revision, runs the reviewed target tests in isolation,
scores all dimensions against the trusted policy, and publishes a commit-bound
status. The composite does not independently perform that deployment.

## Candidate checklist

1. Choose an immutable candidate commit; build a wheel from that checkout and
   install it in a clean environment. Verify the package version and included
   standards/spec files. Pin the consumer action to that same commit.
2. The read-only consumer smoke runs on same-repo pull requests changing its
   inputs, checking out the exact PR head, and can also run manually after the
   workflow reaches main. Run it on the candidate. The consumer is a
   standalone toy Python repository, not the Forge source checkout. Inspect both
   outcomes and retained summaries: a clean change, a known blocked change,
   and a missing-revision error that produces no verdict and fails nonzero.
3. For claims about the full gate, run the separate trusted-test fixture in
   isolation with no private code or credentials. A failing trusted test must
   block even when the standalone composite has no matching static finding.
   Missing evidence never counts as successful execution.
4. Save the candidate SHA, package version, spec identifiers and checksums, and
   links to the exact hosted workflow runs. Compare the action and package from
   the same pinned revision; a hosted result is required for a release claim.
5. Keep policy revision and fingerprint in every retained scorecard. A reviewed
   policy upgrade requires rescoring with the new policy against pinned inputs;
   old scorecards remain historical evidence and must not be rewritten.
6. Obtain owner review of the unique Marketplace name, release notes, permissions
   and Developer Agreement in the release form. Do not publish from this smoke
   workflow; it does not create a release, tag, status or PR comment.

A passing local test is not a hosted Consumer proof. A passing composite is not
a successful trusted-test run. A missing or skipped applicable security check is
not a release acceptance pass.
