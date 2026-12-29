# Saved output of the free checks

Console output of checks that need no paid model call, run on 2026-12-04 to 2026-12-06. Local paths and the local account name are replaced.
The leak check **exits with status 1 on purpose**: it is not clean when sets are pooled (evaluation
report, section 7). `guardrail_breaks.txt` (37 of 37 caught) and `scorer_breaks.txt` (52 of 52) are the saved results of
breaking the guardrails and the scorers on purpose in a copy; the break scripts themselves are local
tools and are not published. `container_checks.txt`, `upload_and_id_checks.txt` and `page_checks.txt` cover the image, the upload
and the pages; `cloud_deployment.txt`, `cloud_checks.txt`, `cloud_held_requests.txt` and
`cold_start.txt` hold the observations of the deployed service; `raw_text_check.txt` searches the frozen-system attacked runs for the planted text (`../../SECURITY_AUDIT.md`).
