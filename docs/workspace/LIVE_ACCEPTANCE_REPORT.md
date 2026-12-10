# Live acceptance — VNExtract Cloud Split

## Post-deployment recheck — P1 patch `0a85b591` (2026-12-10)

**Layer 1: GO for the audited technical Production scope on source `0a85b591`: Cloud Split/XML, tested RBAC/tenant controls, Period/Policy/Quotes and ADR-043. Layer 2: CONDITIONAL GO for supervised accepted examples only, not arbitrary scanned invoices.** The four P1 source fixes pass local/CI verification and measured live regressions; Vercel identity, operator SQL comparison and final live tenant probes are closed at the evidence levels below. This supersedes the earlier NO-GO/CONDITIONAL decisions for this patch's acceptance gates. It is not a universal security guarantee, financial/legal certification, load/SLA acceptance or general OCR accuracy claim.

### Publication and runtime identity

Operator-approved source commit **[`0a85b591dc38165259b60f6706648a115ab692a8`](https://github.com/philipsgn/vn-invoice-extractor/commit/0a85b591dc38165259b60f6706648a115ab692a8)** was committed and pushed to `origin/main`. It contains exactly the seven approved paths: three source files, three test files and this report. No `.agents/skills/`, `.playwright-mcp/`, model, env or secret file was staged. Local/main remote tracking was 0/0 after the push. The 333-pass local test evidence below remains applicable: no further source edit followed it.

- **CI PASS:** [GitHub Actions run 48483374164](https://github.com/philipsgn/vn-invoice-extractor/actions/runs/48483374164), job `148936189806`, completed/success. Public job metadata confirms `head_sha=0a85b591dc38165259b60f6706648a115ab692a8` and `[ubuntu-latest]`; all quality-gate steps succeeded.
- **Vercel deployment success and operator-confirmed alias:** GitHub status for this exact SHA links to [AtiuKEZpR5vEKrsaSyAQzf5SYdg4](https://vercel.com/tanphat260705-3771s-projects/vn-invoice-extractor/AtiuKEZpR5vEKrsaSyAQzf5SYdg4). The Production alias was exercised after this success and demonstrably serves the new 12/1-count behavior. On 2026-12-10 the operator explicitly confirmed in Vercel Dashboard that this deployment has Source `0a85b591` and is assigned Production domain `vn-invoice-extractor.vercel.app`. Alias/source confirmation is therefore closed using operator dashboard evidence, not an independently authenticated Vercel metadata API response.
- **Web health PASS:** `GET https://vn-invoice-extractor.vercel.app/api/v1/health`, HTTP 200, request `1a99c666`, `healthy`, PostgreSQL **37 tables**, Supabase Storage, remote worker enabled. A low ephemeral-disk warning remains visible; it is not being represented as persistent document storage.
- **Worker readiness PASS:** HF Space repository and RUNNING runtime remain `24e4e1b482a7e81012dd98c5234c63ea78b15ee5`. Worker health HTTP 200, request `XoXPOb`, `worker_configured=true`, CUDA, `image_ready=true`, `layoutlmv3_enabled=true`, backend `layoutlmv3`. No Worker upload/restart/configuration change or new signed OCR dispatch/callback was performed.

### ADR-043 live replay

The retained authenticated admin browser opened `/workspaces/ws_9b3b816227/rag` and clicked the November multi-step audit chip. The brief now shows **12 documents**, not zero. Seven HITL links lead to Inspector, Reconcile and Dashboard; expanded `<details>` shows ten trace records, all `ok`, using `deterministic_state_graph`. The monitored interaction recorded **0 JS console errors, 0 page errors and 0 HTTP 500**. Local evidence: `.playwright-mcp/audit-0a85b591-20261210/copilot-count12.png` and `copilot-desktop.png`; these remain untracked.

Two complete API rounds exercised workspace and stationery-document scope through all three interfaces: **12 successful HTTP 200 responses, 102 trace records, 0 tool errors and 0 prepared-statement errors**. Every successful response had `evidence_verified=true` with every trace status `ok`; workspace briefs show 12 documents and document briefs show 1. The initial round also verified all four ADR-043 metadata fields on every interface: `AGENTIC_AUDIT`, `MULTI_STEP_AUDIT_GRAPH`, `deterministic_state_graph`, HITL true. The second round was deliberately run after receipt of the operator's SQL BEFORE snapshot.

| Endpoint | Initial workspace / document request IDs | Round after operator BEFORE | Result |
| --- | --- | --- | --- |
| `POST /copilot/audit-investigate` | `2f0f7e0c` / `a3921771` | `f36959ae` / `1b570d21` | 200; counts 12/1; verified true; every trace ok |
| `POST /copilot/query` | `02f721cc` / `20b8513b` | `267463ce` / `f08fe319` | 200; counts 12/1; verified true; every trace ok |
| `POST /rag/chat` | `695efd2a` / `b4e6f6e9` | `8a2359a4` / `4af11689` | 200 SSE, terminal done=true; counts 12/1; verified true; every trace ok |

Stationery scope citations remain confined to `doc_a197e03d8955`, with total **3,300,000 VND** and VAT **300,000 VND**. Empty direct-audit document scope returns HTTP 200, request `076838a5`, abstained=true, verified=false, `DOCUMENT_NOT_FOUND_IN_WORKSPACE`, citations empty. Three cookie-free requests independently returned 401/UNAUTHENTICATED: audit `510e5a80`, query `d5127b6a`, chat `676c758c`. Seven source tax IDs were compared in-memory against all captured responses, with zero raw matches. No credentials or source identifiers are exposed by that comparison.

**Failure-path boundary:** no exception was deliberately injected into Production. The rule that tool failure must set verified=false, record redacted tool_errors and warn/abstain is proven by the TDD test and successful CI, not by a fabricated live failure. Successful live traces prove the observed healthy path. Sanitized machine evidence is retained locally in `.playwright-mcp/audit-0a85b591-20261210/probe-summary.json`.

### Read-only non-regression and immutability

| Check | Fresh result |
| --- | --- |
| Accepted originals | Stationery remains exported/v5; XML control `doc_efab23295974` remains exported/v2. Existing review audit `aud_cfd82d552f66` remains, request `f3ad417d`. |
| MISA precheck | Request `8f1483a8`: 200, can_export=true, zero failed validations, two already-exported warnings. No export batch created. |
| Existing stationery workbook | Downloaded again: 5,866 bytes, 13 columns, SHA-256 `d9dcd5296ae27b25cb865f207c3fb5db332465bb4e486b1d647519178d49bfd8`; quantity 3, price 1M, net 3M, VAT 10%/300k, accounts `6422; 111`. |
| Existing XML workbook | Downloaded again: 6,013 bytes, 13 columns, SHA-256 `62132770a62799ff2d48096cee9b04554ed888302645fc8ec7cb6cbc41168074`. Both hashes match the accepted artifacts; this is not a new export-generation or installed-MISA import test. |
| Reconciliation | Request `7516df31`: XML `doc_2126f132ed45` remains matched, score 1; no reconciliation POST. |
| Policy | Request `6eef1a3e`: WARNING, one breach, statutory_override_allowed=false. |
| Quotes | Request `ca0e6daa`: spread 25%, invoice variance 4%, PASS. |
| Period | Requests `4dd802ba`, `8f40471b`: 12 financial documents, 10 blockers, can_close=false, period open. No close/reopen request. |
| API before/after | Between `2026-12-10T05:59:17.654Z` and final snapshot `2026-12-10T06:12:37.583Z`, the compared 13 active documents, 12 current extractions (contents, versions, items, validations) and full checklist remained unchanged. |

Two parallel request-context reads initially timed out; one bounded browser-fetch retry returned 200 for reconciliation and audit. These are recorded as client-observed timeouts, not invented HTTP 500s. No workflow mutation was used to force a green result.

Operator-supplied **BEFORE/AFTER-0a85b591** (capture timestamps and underlying SQL text not supplied in the replies):

| Table | Actual rows / state groups | States | BEFORE fingerprint | AFTER |
| --- | --- | --- | --- | --- |
| documents | 14 / 4 | approved 2; exported 2; needs_review 9; uploaded 1 | `3beeac786fd4e4b52af078c8da7dabe4` | `3beeac786fd4e4b52af078c8da7dabe4` — MATCH |
| extractions | 27 / 9 | v1/current=0:6; v1/current=1:7; v2/current=0:5; v2/current=1:1; v3/current=0:2; v3/current=1:3; v4/current=0:1; v4/current=1:1; v5/current=1:1 | `2e1c872bc1cd97c0a066f2802ebc7418` | `2e1c872bc1cd97c0a066f2802ebc7418` — MATCH |
| accounting_periods | 1 / 1 | open 1 | `552725254d236466bd593496b58a719e` | `552725254d236466bd593496b58a719e` — MATCH |

The operator was explicitly notified after the second six-probe round to rerun the identical SQL as AFTER-0a85b591. The first reply contained a placeholder and was not accepted as evidence; the subsequent actual three-row result on 2026-12-10 matches all BEFORE fingerprints and state distributions. **PASS — no net state change detected across the three scoped business tables, based on operator-supplied PostgreSQL snapshots plus matching independent API projections.** In the AFTER output, the column labelled row_count contains state-group counts (4/9/1); summing each state distribution confirms physical totals of 14/27/1, unchanged from BEFORE. These fingerprints are not compared against a different prior audit query. This is not independently executed SQL or a cryptographic/transaction-log attestation: absent SQL text/timestamps and before/after fingerprints cannot establish column coverage or exclude transient writes subsequently restored. Auth/chat metadata writes are outside the three-table comparison; no blanket zero-write claim is made.

### Final authorized tenant-isolation closure (2026-12-10)

The operator explicitly authorized parsing **only the local `demo_users` assignment** in `scripts/seed_demo.py`, without executing/importing seed code or logging credentials, for these final probes. The harness used AST/literal parsing and an in-memory HTTP session; login returned HTTP 200. No password, bearer token or cookie was printed, saved as probe evidence or included in this report. The earlier credential-source review restriction is resolved by this exact source/method authorization, not bypassed. No seed, account creation, membership edit or financial-data mutation was run. Normal authentication/session metadata writes are outside the business-table zero-mutation claim.

**Outsider principal → retained workspace `ws_9b3b816227`: 7/7 PASS.** The valid demo chief session has no access to this workspace; every required operation returned HTTP 403/FORBIDDEN. Download requests did not follow redirects.

| Operation | Live endpoint suffix under `/api/v1/workspaces/ws_9b3b816227` | HTTP / error | JSON request ID |
| --- | --- | --- | --- |
| Agentic audit | `POST /copilot/audit-investigate` | 403 / FORBIDDEN | `5eb897b1` |
| Original file | `GET /documents/doc_a197e03d8955/file` | 403 / FORBIDDEN | `fd22e2d3` |
| Extraction | `GET /documents/doc_a197e03d8955/extraction` | 403 / FORBIDDEN | `74dcab2f` |
| MISA download | `GET /exports/exp_4fddc5706367/download` | 403 / FORBIDDEN | Not present in returned JSON |
| Policy | `GET /expense-policies` | 403 / FORBIDDEN | `b6d3b00b` |
| Quotes | `GET /quotes/compare?rfq_code=LIVE_HP_PRO` | 403 / FORBIDDEN | Not present in returned JSON |
| Period checklist | `GET /periods/2026-11/checklist` | 403 / FORBIDDEN | `a1f90ec0` |

**Foreign-document scope with an otherwise authorized principal: 3/3 PASS.** The existing admin browser can access both `ws_default` and the retained workspace. Because no existing document witness was available in `ws_default`, the negative test used the real, already verified stationery document `doc_a197e03d8955` from **`ws_9b3b816227` as source**, queried with **`ws_default` as target workspace**. This is an explicit reverse-direction foreign-document test, not a newly seeded document, nonexistent ID or claim that the opposite direction was also exercised. It tests document-scope filtering independently of outsider membership denial.

| Target API under `/api/v1/workspaces/ws_default` | HTTP | Request ID | Result |
| --- | --- | --- | --- |
| `POST /copilot/audit-investigate` | 200 | `7f7a354f` | abstained=true; DOCUMENT_NOT_FOUND_IN_WORKSPACE; verified=false; citations=[]; findings contain only inventory count |
| `POST /copilot/query` | 200 | `d398084a` | abstained=true; DOCUMENT_NOT_FOUND_IN_WORKSPACE; verified=false; citations=[] |
| `POST /rag/chat` | 200 SSE / done=true | `403ea01c` | abstained=true; DOCUMENT_NOT_FOUND_IN_WORKSPACE; verified=false; citations=[] |

After these final probes, read-only checks confirmed the retained workspace still has **13 active document IDs/statuses unchanged** against the earlier API baseline, period **open**, `can_close=false`, HTTP 200; checklist request `8c939631`. The operator SQL BEFORE/AFTER pair above brackets the preceding six-probe Agentic replay, not these later denial probes; no new direct SQL snapshot is claimed for the later checks. The responses show no workspace-wide fallback in the foreign-document cases. No approval, close/reopen, delete, reconciliation write, new export or new OCR job was performed.

### P1 closure and updated decision

1. **Prepared-statement compatibility:** patched and covered by connection-kwargs test; no prepared errors across the 102 observed API trace records or ten UI trace records after deploy. This is measured bounded evidence, not a universal reliability SLA.
2. **Wrong count:** closed on the measured live workspace/document paths, all three interfaces plus UI.
3. **False verified flag on tool error:** implementation and negative-path TDD/CI pass; healthy live responses show verified=true only with all trace statuses ok. Fault injection was not performed live.
4. **Stale duplicate lifecycle:** source fix and temp-DB EXACT/FAIL → NEAR/WARNING → CLEAN/PASS regression pass, including Export recovery and preservation of other rules/workspace data. No destructive live state transition was fabricated, and historic records were not bulk-repaired. Existing accepted-document precheck remains green.

**Layer 1 — GO for the audited technical Production scope:** the four P1 fixes, Ubuntu CI, successful deployment, operator-confirmed Production alias/source, healthy three-tier metadata, correct 12/1-document ADR-043 responses, read-only MISA/policy/quote/period regressions, matching operator SQL snapshots, 7/7 outsider denials and 3/3 foreign-document abstentions satisfy the specified gates with the directional and evidence limits stated above. No acceptance blocker remains in that measured scope. Signed-worker dispatch/callback was not newly exercised by this read-only recheck, fault injection was local/CI only, and this does not certify every workspace, arbitrary financial data, throughput/SLA or regulatory correctness beyond the tested fixtures.

**Layer 2 — CONDITIONAL GO, no broad scan rollout:** the four other original synthetic images still need correction; no new OCR job or >=30 de-identified real-SME benchmark was run. The duplicate-lifecycle source defect is now patched, so it is not carried forward as an unchanged code defect; the OCR/generalization evidence gap remains independent.

No production source, env/secret, HF deployment or live business record was changed during this recheck. The seven-file source commit is already published; the operator authorized committing/pushing only this final report as the subsequent documentation closure. Browser artifacts/skills remain excluded. The report-only publication does not change application source relative to `0a85b591`.

---

## Local Production patch candidate — four P1 fixes, awaiting publication approval (2026-12-10)

**Local regression gates: PASS. Production verdict is not upgraded by these offline results.** This uncommitted candidate is based on `91d5cc4f13bbf8f889b0f119b06827db8beeda06`; no push/deploy or new live probe was performed in this patch phase. Operator approval is required before committing/pushing. The live findings below remain the last measured Production evidence until the new SHA is deployed and re-audited.

TDD evidence: tests were added/strengthened before any source edit. The RED run exited 1 with **6 failed, 2 passed**, reproducing missing `prepare_threshold`, workspace/document counts of zero, verified evidence despite tool failure, missing partial-failure abstention and stale exact-duplicate FAIL. After the minimal source fixes, the focused suite passed **22/22**.

| P1 | Local fix and regression proof |
| --- | --- |
| PostgreSQL prepared statements | `src/database.py` passes `prepare_threshold=None` to psycopg. `tests/test_v3_postgres_compat.py` verifies the actual connection-call kwargs using a fake driver; no real PostgreSQL connection or secret is used. |
| Audit document count | `src/rag/audit_agent.py` prefers `document_count`, with legacy `invoice_count` fallback. Workspace fixture asserts 3 documents in findings/brief; document fixture asserts 1 in findings/brief. |
| Partial tool failure | Gather-evidence errors are redacted into `findings.tool_errors`, set `evidence_verified=false` and `PARTIAL_TOOL_FAILURE`; the brief begins with an explicit incomplete-verification warning. With no remaining evidence the agent abstains. A simulated prepared-statement error and a no-evidence/redaction case are covered. |
| Stale duplicate validation | `src/reconcile/bank_matcher.py` retires the literal `RULE_DUP_` family for the current extraction in the same transaction before inserting fresh reconciliation rules. Portable `LIKE ... ESCAPE '!'` avoids treating underscores as wildcards. Temp-DB regression covers EXACT/FAIL → NEAR/WARNING → CLEAN/PASS, removal of stale rules, Export precheck recovery, preservation of unrelated rule IDs and another workspace's validation. |

Final source verification used **Python 3.10.11**, all four CPU thread limits set to 2, cloud connection variables blank only in isolated test processes, short temporary paths and temporary SQLite/storage/export locations. A test-process audit guard also rejected opening the real `data/app.db` or its WAL/SHM files. Production env/secrets were not changed.

| Gate after final source edit | Exit | Measured result |
| --- | ---: | --- |
| App import | 0 | `App integrity verified!` |
| `eval_golden_xml.py` | 0 | n=10, SHA integrity/field exact match/rule verdict accuracy all 1.0, all_passed=true |
| `eval_golden_e2e.py` | 0 | 4/4 checks, MISA 13 columns, all_passed=true on temporary DB/exports |
| `eval_ocr_synthetic_holdout.py` | 0 | n=30, scope `synthetic_digital_pdf_refinement_smoke_test`, field exact match 0.9667, false-green rate 0, peak RSS 48.46 MB, all_passed=true; not a real scanned-document benchmark |
| Full pytest, including local model runtime tests | 0 | **333 passed, 3 deselected, 0 failed, 0 skipped**, 220.58 s; 106 dependency warnings. Both sliding-window checkpoint tests ran; no checkpoint skip/fail condition was weakened. |
| Both Node DOM/direct-upload suites | 0 | **23 passed, 0 failed, 0 skipped** |
| `git diff --check` | 0 | No whitespace errors; Git also emits existing LF/CRLF conversion notices |

Only three tests were deselected to honor the prohibition on accessing real database metadata/content: `test_r3_boundary_eval_never_touches_production_db`, `test_t3_r3_r4_factbench_offline_isolation_and_storage_db_non_pollution`, and `test_t4_e2e_05_factbench_rq1_rq2_healthcheck_backup_restore_and_prod_non_pollution`. Thus this is not a claim that the entirely unfiltered test command ran. All selected tests, including the async worker-runtime case, passed in this run.

Proposed tracked publication scope is exactly seven files: `src/database.py`, `src/rag/audit_agent.py`, `src/reconcile/bank_matcher.py`, `tests/test_v3_postgres_compat.py`, `tests/test_agentic_audit_copilot.py`, `tests/test_p1_end_to_end_integration.py`, and this report (including the preceding independent audit). No Rule Pack, verification module, dependency file, checkpoint, README/PLAN, skill or browser artifact is included.

After operator-approved publication: verify CI and Production alias/source for the new SHA; check app/worker health; repeat UI plus all three ADR-043 APIs with workspace count 12 and document count 1; inspect every tool trace and evidence-verification flag; compare fresh operator SQL BEFORE/AFTER if supplied; repeat read-only MISA/policy/quote/checklist regressions. The pending outsider/foreign-document evidence from the audit is still required for a complete tenant-isolation acceptance. **Layer 1 remains the last live NO-GO pending these measurements. Layer 2 remains CONDITIONAL GO for supervised accepted examples, not broad OCR acceptance.**

---

## Independent production audit — target main `91d5cc4` (2026-12-10)

**Layer 1: NO-GO for unrestricted Production acceptance including ADR-043. Layer 2: CONDITIONAL GO for supervised, explicitly limited image use; no general-purpose scanned-invoice acceptance.** Successful health checks and HTTP 200 responses do not close the live correctness/reliability blockers below. The already accepted stationery/XML export path passed read-only regression checks; this does not supersede those blockers.

Target source: `91d5cc4f13bbf8f889b0f119b06827db8beeda06`. Local `main` and `origin/main` were 0/0 at this SHA, and `git diff --check` exited 0 before the report edit. Pre-existing `.agents/skills/` was untracked. Browser evidence is also untracked under `.playwright-mcp/audit-91d5cc4-20261210/`. No production source, environment, secret, checkpoint or deployment was changed, and no live upload, extraction job, approval, reconciliation write, export-batch creation, period close/reopen or deletion was performed. The real local `data/app.db` was not accessed.

### 1. CI/CD and three-tier health

| Gate | Result | Fresh evidence |
| --- | --- | --- |
| Exact-SHA GitHub CI on Ubuntu | PASS | [Run 48469401133](https://github.com/philipsgn/vn-invoice-extractor/actions/runs/48469401133), job `148889487530`, `head_sha=91d5cc4f13bbf8f889b0f119b06827db8beeda06`, labels `[ubuntu-latest]`, completed/success. Dependency installation, app import, three evaluators, pytest, both Node suites and whitespace step all succeeded. These are remote CI results, not a newly executed local full suite. |
| Vercel commit deployment | PASS | GitHub status for the exact target SHA: success, [deployment C6MX3WQzwuXudu5FVM8mz6JxKDCh](https://vercel.com/tanphat260705-3771s-projects/vn-invoice-extractor/C6MX3WQzwuXudu5FVM8mz6JxKDCh). |
| Current Production alias → exact SHA | NOT VERIFIED | A successful commit status alone does not prove the current alias points to that deployment. Deployment metadata API returned 403/forbidden. The local CLI had no configured credentials and failed; no login/configuration change was made. Operator dashboard confirmation remains requested. All app-live findings below identify the tested alias, without falsely certifying its SHA. |
| Requested `GET /api/health` | FAIL: 404 | JSON not-found response, request ID `61c21ee2`. This path is not the working health route. |
| Actual `GET /api/v1/health` | PASS | HTTP 200, `status=healthy`, PostgreSQL, 37 tables, Supabase Storage, `remote_worker_enabled=true`. Final app request ID `321c53c6`; edge ID `hkg1::iad1::sjmkz-1796878089984-1ef46696bdac`. This proves connectivity/metadata, not a new signed worker dispatch/callback round trip. |
| HF Worker identity and readiness | PASS | Public Space API returned repository and RUNNING runtime SHA `24e4e1b482a7e81012dd98c5234c63ea78b15ee5`, `zero-a10g`, domain READY. `/api/v1/worker/health` returned HTTP 200, `status=ok`, `worker_configured=true`, `device=cuda`, `image_ready=true`, `layoutlmv3_enabled=true`, backend `layoutlmv3`. No new OCR job or HMAC callback was submitted. |

### 2. ADR-043 browser and live API probes

The existing authenticated browser session was independently checked through `/api/v1/profile`: HTTP 200, `usr_admin_default`, role `admin`. Workspace `ws_9b3b816227` was preserved.

Real Playwright opened the workspace RAG page and clicked **Rà soát rủi ro thuế, hạn mức & khóa kỳ tháng 11/2026**. The response completed with seven HITL action links targeting Inspector, Reconcile and Dashboard. Opening the `<details>` element displayed ten trace records across the five graph nodes, using `deterministic_state_graph`. No action link was used to approve or close anything. The monitored chip execution had zero JS console errors, page errors or HTTP 500 responses. Initial page load did emit a favicon 404; it is not an application-API 500.

| Probe | Result | Evidence |
| --- | --- | --- |
| `POST /copilot/audit-investigate`, workspace scope | FAIL for complete investigation; HTTP contract fields present | HTTP 200, request `7aa018c4`, correct `intent=AGENTIC_AUDIT`, `sub_type=MULTI_STEP_AUDIT_GRAPH`, `graph_engine=deterministic_state_graph`, `human_in_the_loop=true`. Two tools errored with PostgreSQL prepared-statement collisions, but response still had `evidence_verified=true`, `abstained=false` and a normal brief omitting the failed tax/policy sections. Four actions rather than the successful run's seven. |
| `POST /copilot/query`, workspace scope | PARTIAL PASS | HTTP 200, request `9203f6b1`, all four ADR-043 metadata fields correct, seven HITL actions and no tool errors in this response. Document count in the brief is nevertheless wrong. |
| `POST /rag/chat`, workspace scope | PARTIAL PASS | HTTP 200 SSE, terminal `done=true`, all four metadata fields correct, seven actions, no tool errors. Reader was cancelled after the terminal event rather than waiting indefinitely for EOF. This stream does not expose a JSON request ID. |
| Empty document scope, direct audit endpoint | PASS | HTTP 200, request `616697bc`, `abstained=true`, `DOCUMENT_NOT_FOUND_IN_WORKSPACE`, citations empty. No workspace fallback. |
| Empty document scope, query and SSE | SAFE ABSTENTION; CONTRACT MISMATCH | Query request `5c42fa9c` and SSE both return HTTP 200, `abstained=true`, empty citations, but reason is `INVALID_DOCUMENT_SCOPE`, not the requested common `DOCUMENT_NOT_FOUND_IN_WORKSPACE`. |
| Soft-deleted document scope | PASS | Direct audit request `c5d17fe5`, ID `doc_2e0b90d21ce6`: HTTP 200, `DOCUMENT_NOT_FOUND_IN_WORKSPACE`, citations empty. No record was deleted by this audit. |
| Existing document from another workspace | NOT VERIFIED | Admin can list `ws_default`, but it has no document witness available through the list API. An operator read-only SQL lookup for an existing foreign ID was requested. A soft-deleted ID is not being misreported as a foreign-tenant witness. |
| Stationery document scope, all three APIs | PASS for scope and amounts | Direct audit `90c325a5`, query `4900a580`, and terminal SSE response cite only `doc_a197e03d8955`; total 3,300,000 VND, VAT 300,000 VND; no other invoice included. Direct/query tool traces contain no errors. |
| Unauthenticated access, all three APIs | PASS | Fresh cookie-free context: audit/query/chat each HTTP 401 `UNAUTHENTICATED`. Edge IDs respectively `hkg1::iad1::b6ktd-1796877950412-76533aa36511`, `hkg1::iad1::97hdv-1796877950697-8ab157c66641`, `hkg1::iad1::97hdv-1796877950985-a037ee178e60`. |
| Outsider tenant matrix: audit, file, extraction, MISA, policy, quotes, period | BLOCKED / NOT RUN | No successful outsider login or 403 matrix was obtained. Automatic review rejected obtaining a demo password from GitHub; after account authorization it also rejected the local-fixture method because exact source/method approval was not yet recorded. The operator was asked to authorize parsing only `demo_users` in local `scripts/seed_demo.py`, without executing seed code, or provide an authenticated outsider session. No bypass or cloud credential/configuration change was attempted. No prior audit's 403 results are reused as fresh evidence. |
| Existing-source PII redaction | PASS within observed samples | Seven unique tax IDs from current source extractions were compared in-memory against seven captured direct/query responses' answer, citations, findings and tool trace: zero raw matches. Document-detail vendor tax ID was redacted. No raw identifier is recorded here. This does not prove arbitrary secret/title/metadata inputs are safe; no source canary was injected into Production. |

Desktop screenshot: `.playwright-mcp/audit-91d5cc4-20261210/copilot-desktop.png`; mobile screenshot: `.playwright-mcp/audit-91d5cc4-20261210/copilot-mobile.png`. The desktop capture contains the expanded trace. At 390×844 the document scroll width equals 390, but visual inspection shows the expanded sidebar and narrow knowledge panel make the chat impractical; absence of horizontal document overflow is not mobile usability acceptance. Raw Markdown markers also remain visible in the answer text. Evidence files are local/untracked and are not being published with this report.

### 3. Business-table immutability evidence

The operator supplied the following **BEFORE** result from a repeatable-read, read-only PostgreSQL transaction at **2026-12-10 04:31:14.662605+00**. Query scope includes soft-deleted documents and every extraction version; it emits only counts, state distributions and MD5 row-content fingerprints, not document content.

| Table | Rows BEFORE | State distribution BEFORE | Fingerprint BEFORE |
| --- | ---: | --- | --- |
| `documents` | 14 | approved 2; exported 2; uploaded 1; needs_review 9 | `8395bf6d42399ed3145f3357d30fe5ec` |
| `extractions` | 27 | v1/current=0: 6; v1/current=1: 7; v2/current=0: 5; v2/current=1: 1; v3/current=0: 2; v3/current=1: 3; v4/current=0: 1; v4/current=1: 1; v5/current=1: 1 | `7f043f254890bf210d15ac127c40abfb` |
| `accounting_periods` | 1 | open 1 | `8554cadfc8f73ce434743f394a1bf67f` |

**PostgreSQL AFTER is pending operator output; table-level Zero DB Mutations is not yet certified.** The operator was asked to rerun the identical query after the Agentic Audit calls. MD5 here is a change-detection fingerprint, not a cryptographic attestation; equal before/after states also cannot exclude a transient write followed by restoration.

Separately, authenticated API snapshots before/after did match: 13 active document IDs/statuses/update/deletion fields unchanged; 12 current extractions with financial contents, versions, line items and validations unchanged; complete period checklist unchanged, still `open` and `can_close=false`. Final checklist request `60ea9d80`. These API projections do not include all 27 extraction-history rows and do not replace the missing SQL AFTER snapshot. The difference between 14 SQL documents and 13 active API documents is the preserved Trash record.

The read-only guarantee being evaluated concerns business data and Agent tools. The browser's normal chat flow supplies a session ID and can persist conversation records (`rag.py:193–195`, `templates/rag.html:175,322`); authentication also writes auth/session metadata. No claim of zero writes across every database table is made.

### 4. Read-only production non-regression

| Check | Result | Evidence |
| --- | --- | --- |
| Stationery original | PASS | `doc_a197e03d8955`, v5, `ext_456d55de6f51`, exported; 3.3M total / 300k VAT. Existing `REVIEW_APPROVE` audit ID `aud_cfd82d552f66` remains. No new review was submitted. |
| XML control | PASS | `doc_efab23295974`, v2, `ext_d25e9c5d83e9`, exported. |
| Existing image MISA workbook | PASS | Batch `exp_4fddc5706367` downloaded live, 5,866 bytes, SHA-256 `d9dcd5296ae27b25cb865f207c3fb5db332465bb4e486b1d647519178d49bfd8`. Read-only Python 3.10 workbook inspection: sheet `MISA_SME_2024`, 13 columns, 3 rows. Item quantity 3, unit price 1M, net 3M, VAT rate 10%, VAT 300k, accounts `6422; 111`. Hash matches previous accepted artifact. |
| Existing XML MISA workbook | PASS | Batch `exp_61339ec25e0c` downloaded live, 6,013 bytes, SHA-256 `62132770a62799ff2d48096cee9b04554ed888302645fc8ec7cb6cbc41168074`. Same sheet/13 headers, 4 rows; hash matches previous accepted artifact. Both workbooks were read with `read_only=True`; neither was rewritten. This is not a new export-generation or installed-MISA import test. |
| Precheck | PASS | HTTP 200, two accepted documents, `already_exported_count=2`, `failed_validation_count=0`, `can_export=true`, ALREADY_EXPORTED warnings. No new batch created. |
| Bank reconciliation | PASS | Read-only GET HTTP 200; XML `doc_2126f132ed45` still `matched`, score 1. No reconciliation POST. |
| Expense policy | PASS | HTTP 200, request `f955abc8`, 18M against LIVE_MEALS_CAP 10M → WARNING; `statutory_override_allowed=false`. |
| Quote comparison | PASS | HTTP 200, request `725ba559`, two quotes, spread 25%; invoice 10.4M vs baseline 10M, variance 4%, tolerance 5%, PASS. |
| November checklist | PASS | HTTP 200, 12 financial documents, 10 blocking items, 9 warnings, `can_close=false`, period open. No close/reopen invoked. |

Some request-context reads timed out and succeeded on a bounded retry; these timeouts are not counted as HTTP 500. No application HTTP 500 was captured in the successful listed probes. PostgreSQL tool errors inside an HTTP 200 remain failures, not green results.

### 5. Findings and required operator-approved follow-up

1. **P1 — Incorrect financial-audit document count.** `src/rag/audit_agent.py:329,341,793` reads `invoice_count`, while `src/rag/analytics_tools.py:113` returns `document_count`. Reproduction: click the November audit chip or submit its prompt through query/audit APIs. Brief says **0 documents** with 113.4M VND spending, while inventory/checklist contains 12 financial documents. Document-scope spending metadata also incorrectly says zero despite the correct 3.3M amount. Fix the mapping and assert both workspace/document counts in regression tests after operator approval.
2. **P1 — Tool failures are presented as verified investigation.** Live request `7aa018c4` contains `prepared statement "_pg3_0" already exists` from non-cash-tax retrieval and `"_pg3_1" already exists` from policy evaluation. Response still sets `evidence_verified=true`, `abstained=false` and omits those sections from the brief. Exception capture is at `audit_agent.py:381,472`; critic acceptance at `audit_agent.py:607–617` does not require mandatory tools to succeed. Production investigation must explicitly degrade/abstain when required evidence tools fail and expose the incomplete coverage in the brief.
3. **P1 operational candidate — PostgreSQL prepared-statement compatibility.** `src/database.py:258` opens psycopg connections without an explicit prepared-statement policy. Collision is measured; the exact connection endpoint, pooler mode/version and root cause were not inspected, so a specific Supabase configuration is not asserted. Review pooler compatibility before an approved fix. Psycopg documents disabling preparation with `prepare_threshold=None` for middleware without compatible support; supported newer PgBouncer configurations have additional conditions. [Primary reference](https://github.com/psycopg/psycopg/blob/master/docs/advanced/prepare.rst). No DB adapter/env change was made here.
4. **P2 — Inconsistent empty-document-scope reason.** `src/rag/copilot_engine.py:124` returns `INVALID_DOCUMENT_SCOPE`; direct audit returns `DOCUMENT_NOT_FOUND_IN_WORKSPACE`. All observed variants safely abstain, but the requested unified API contract is not met.
5. **P2 — Health path and UI polish.** `/api/health` is 404; use/document the actual route or add a compatibility route only after approval. Initial favicon request is 404. Mobile sidebar/knowledge layout is not accepted; the desktop answer shows Markdown source markers. These observations do not imply a data-isolation breach.
6. **Existing P1 — Stale duplicate-rule lifecycle remains open.** `src/reconcile/bank_matcher.py:601–605` replaces only each newly returned rule ID; it does not retire a previous duplicate category when the category changes. No reconciliation write was used to reproduce this on live in this audit; source inspection confirms the previously reported lifecycle gap is still present.

### 6. Go Production decision and audit limits

| Layer | Decision | Boundary |
| --- | --- | --- |
| 1 — Cloud Split, XML, RBAC, period/policy/quotes and ADR-043 as a combined Production release | **NO-GO** | Core health and existing XML/stationery-to-MISA regressions pass, but the new audit brief is numerically wrong and can call incomplete evidence verified. Exact Production alias identity, outsider matrix, foreign-document live witness and SQL AFTER comparison remain unclosed. Existing HMAC dispatch/callback is not freshly re-exercised by health checks. |
| 2 — OCR/generalization across arbitrary photographs/scans | **CONDITIONAL GO only for supervised accepted examples; no broad rollout** | The other four original synthetic images remain needs_review. No OCR rerun or real-data accuracy evaluation was performed here; no >=30 de-identified SME document benchmark has been supplied. Existing stale duplicate-rule P1 is not fixed. One accepted synthetic stationery invoice is not evidence of general OCR production readiness. |

This audit changed only this tracked report, with temporary browser/probe evidence left untracked; no commit/push/deploy was performed. Local workbook verification initially encountered a Windows console encoding error, then was rerun successfully with UTF-8 output; the successful exit-0 results are the ones reported above.

**Audit handling exception:** one broad source read unintentionally displayed repository-public demo credential literals in tool output. They are deliberately not repeated or stored in this report. No runtime service secret, bearer token, cookie or downloaded signed URL was printed. Subsequent probes use filtered outputs. This exception means the strict no-password-in-audit-log requirement was not met by that source-read step; it is not concealed as a clean handling PASS.

Remaining evidence can be appended without changing Production code: operator SQL AFTER matching the three BEFORE fingerprints, explicit permitted outsider-login method or an existing outsider session, an existing foreign-document witness if available, and Vercel dashboard confirmation of alias/source. Fixes to the P1 production defects require separate operator authorization and fresh live re-verification.

---

## Final — stationery image → Review/Audit → live MISA13 verified (2026-12-09)

**GO for the requested stationery-image workflow on the retained live workspace. Overall five-image accounting quality remains CONDITIONAL: the other four originals still require correction.** This acceptance is limited to one synthetic source-correct image and the generated/downloaded workbook; it is not a real-SME benchmark, a production SLA, or an import acceptance test inside installed MISA software.

Application source remains main `59906213` / HF Worker `24e4e1b4`, with the verified FP32 artifact and `VNEXTRACT_EXTRACTION_BACKEND=layoutlmv3` unchanged. Main `1104b8d0` added only the earlier acceptance documentation; its Vercel deployment and GitHub CI run 48278508646 succeeded. This final closure changes documentation only. Post-source-edit QA remains **325 passed / 3 production-DB metadata tests deselected**, including both actual model runtime tests; Node 23/23, app import and all three evaluators PASS. No real local `data/app.db` access or new source edit was needed for this closure.

### Authorized soft-delete and preserved source

The operator explicitly authorized moving **only `doc_2e0b90d21ce6`** to Trash in `ws_9b3b816227`. DELETE returned HTTP 200/deleted=true. Subsequent active/trash lists confirmed the copy is in Trash, all five original image IDs remain active, and no other record was removed. This is a soft-delete, not a physical Storage deletion.

Original stationery file download remained **302 → 200**, **156,813 bytes**, SHA-256 **`81762224168abbc85d03a245a6ce6c6479244be5bc4acb8c98d0316895e0d260`**, matching the local source file. The original five IDs and underlying Supabase object references were preserved. Four other earlier audit-created copies were left unchanged.

### Fresh version, source review and audit

Reconciliation after deletion returned `RULE_DUP_NEAR=WARNING` instead of exact duplicate FAIL. However, current v4 still contained its old `RULE_DUP_EXACT=FAIL`: `_save_reconciliation` replaces only IDs in the new result and does not retire an old rule ID when the duplicate category changes. This is a **remaining P1 stale-validation lifecycle issue** (`src/reconcile/bank_matcher.py`, reconciliation-rule replacement block), not a closed code fix.

The normal re-extraction endpoint was used once on the **same original ID** after the underlying duplicate condition changed. No job was restarted because of an observation timeout. Job **`job_0aa4de449677`**, created 10:26:56 UTC, completed 10:27:18 UTC, attempts=1, done/100%, produced **`ext_456d55de6f51`, v5, `layoutlmv3_local`**. Prior v4 and its validation history were retained; no SQL edit, validation deletion, force export or hard-block override was used. A new reconciliation on v5 yielded no FAIL and retained the near-duplicate warning against the distinct synthetic XML control dated 2026-11-10.

Every required source check passed before approval: GTGT invoice 0000101 dated 2026-11-15; seller MST 0312345678; buyer MST 0109876543; cash payment; net 3M, VAT 10%/300k, gross 3.3M. Its one item is `Giấy in Double A A4 80gsm & Bút bi Thiên Long`, unit Thùng, quantity 3, unit price 1M, net 3M, VAT 300k, bbox `[49,553,968,619]`. No field or item was manually seeded from the manifest. Before review, precheck showed zero validation failures and one unapproved document, so export remained blocked by review status.

POST review returned **HTTP 200/approved** under the authenticated **admin** account (not falsely labelled a chief test). Audit GET returned **`aud_cfd82d552f66`**, `REVIEW_APPROVE`, actor `admin@vnextract.vn`, timestamp **10:29:28 UTC** (17:29:28 Bangkok), extraction **`ext_456d55de6f51` / version 5**. The approval comment explicitly records the source values and acknowledges the near-duplicate XML warning, different source dates/buyer identities, and synthetic-test-only scope. After review: precheck **can_export=true, approved_count=1, unapproved_count=0, failed_validation_count=0**.

### Actual live export and workbook checks

POST exports returned **HTTP 201**, batch **`exp_4fddc5706367`**, document_count=1, type `misa_sme_2024`. The downloaded object came from that new **image** batch, not the earlier XML control: authenticated download **302**, Cache-Control **no-store**, Supabase response **200**, **5,866 bytes**, SHA-256 **`d9dcd5296ae27b25cb865f207c3fb5db332465bb4e486b1d647519178d49bfd8`**, matching server metadata.

Read-only inspection of the unchanged downloaded bytes passed all assertions:

| Workbook evidence | Actual value |
| --- | --- |
| Sheet / structure | `MISA_SME_2024`; exactly **13 columns**; header + one item + total row |
| Header columns | Ngày chứng từ; Số chứng từ; Mã đối tượng; Tên đối tượng; Mã hàng; Tên hàng; ĐVT; Số lượng; Đơn giá; Thành tiền; Thuế suất (%); Tiền thuế; Tài khoản hạch toán |
| Date / supplier / item | 2026-11-15; CÔNG TY TNHH VĂN PHÒNG PHẨM SÀI GÒN; source stationery description unchanged |
| Unit / quantity / price | Thùng / **3** / **1,000,000** |
| Net / VAT rate / VAT | **3,000,000 / 10 / 300,000**; net+VAT=3,300,000 matches source |
| Accounting | **6422; 111** |
| Total row | Quantity 3, net 3M, VAT 300k; no double-counted item |
| Excel errors | No error-type cells detected |

The workbook and machine-readable checks remain local under `.playwright-mcp/fp32-local-correction/`, excluded from Git. No workbook was rewritten to pass these checks.

### Final state and remaining limits

- `doc_a197e03d8955` is **exported** at v5; the other four original images remain **needs_review** at their existing post-fix versions. All five original IDs are preserved; only the specifically authorized copy is soft-deleted.
- November checklist: **HTTP 200**, request `32ce80ef`, **12 documents**, **10 blockers**, can_close=false, period open. The one-document reduction is the authorized duplicate removal; the four remaining earlier copies still count. No period was closed to obtain a green result.
- Final health again returned HTTP 200/healthy, PostgreSQL **37 tables**, storage_backend=supabase and remote_worker_enabled=true. An authenticated outsider chief received **403** on this new image MISA batch's download. Final document-scoped SQL on the **image original** returned HTTP 200, request `d7540bd6`, one citation to `doc_a197e03d8955`, total 3.3M/VAT 300k, abstained=false; no workspace-total fallback. The prior five-original-ID run, policy WARNING without statutory override and quotes 4%/PASS with spread 25% remain documented below.
- Remaining P1 quality issues include missing seller MST on printer/education, truncated/placeholder item fields, entertainment VAT and implausible line amount, and fragmented shadow-image rows. Nonempty tables are not treated as correct tables; none of those four images was approved/exported.
- Retire superseded reconciliation rule-family findings atomically in a future code fix and cover FAIL→WARNING/PASS with a temp-DB regression; the v5 regeneration here is an operational recovery, not proof that the stale-rule defect is repaired. Fine-tuning/data work must still use supplier/layout-held-out and de-identified real documents; 11 training layouts and this synthetic acceptance do not establish unseen-provider accuracy or a financial SLA.

## Historical — deployed rerun before authorized duplicate resolution (2026-12-09)

**Deployment/runtime GO; complete image-to-MISA acceptance is still CONDITIONAL.** The original stationery image now matches its source, but exact-duplicate protection correctly blocks it against an audit-created copy. No image has yet been approved/exported after this deployment. The remaining four raw images still require corrections. This section supersedes the pre-deployment state below without erasing its evidence.

### Deployment and QA continuity

User-approved main commit **[`599062136d6a1987af93c95498fc497edc74b42c`](https://github.com/philipsgn/vn-invoice-extractor/commit/599062136d6a1987af93c95498fc497edc74b42c)** contains exactly the eight approved files. No models, screenshots, browser artifacts, skills or independent KIE report were committed. Vercel reported success for this exact SHA: [deployment G6BWTy9aJoheyakgimr5MZTv8Lv1](https://vercel.com/tanphat260705-3771s-projects/vn-invoice-extractor/G6BWTy9aJoheyakgimr5MZTv8Lv1). [GitHub CI run 48276263063](https://github.com/philipsgn/vn-invoice-extractor/actions/runs/48276263063) completed successfully. The reviewed local post-edit QA remains 325 passed / 3 real-DB metadata tests deselected, Node 23/23 and three evaluators PASS; no further source edit followed those tests.

HF revision **[`24e4e1b482a7e81012dd98c5234c63ea78b15ee5`](https://huggingface.co/spaces/phatphan2005/vnextract-worker/tree/24e4e1b482a7e81012dd98c5234c63ea78b15ee5)** changes exactly `inference/web_app/app.py`, `src/rules/column_table_extractor.py`, `src/rules/heuristic_anchor_refiner.py`. Remote metadata verified the inherited FP32 file remains 503,847,324 bytes / SHA-256 `e2234d46649643e88fc1844e242d45f776346dc2d2ef4f02856f96dda1e1f400`, and `VNEXTRACT_EXTRACTION_BACKEND=layoutlmv3` is unchanged. Jobs were dispatched only after HF runtime was RUNNING with `runtime.sha=24e4e1b4…`, and health HTTP 200/image_ready=true/layoutlmv3_enabled=true. No secret/SDK/requirements change.

### Exact original IDs, jobs and persisted results

No upload-complete or new document creation occurred in this rerun. The existing five original IDs were passed once to batch-extract. All jobs finished `done`, progress=100, attempts=1, error_message=null. Dates/times below are UTC on 09/12/2026 (Bangkok = UTC+7).

| Original fixture / document | Job | Created → completed | Current extraction / version / engine | Table result |
| --- | --- | --- | --- | --- |
| 01 / `doc_a197e03d8955` | `job_f89c744a2428` | 10:02:03 → 10:02:25 | `ext_a0ba669a9141` / v4 / `layoutlmv3_local` | 1 complete source-correct row |
| 02 / `doc_198f9a02c70f` | `job_5b6a51452de5` | 10:02:06 → 10:02:32 | `ext_ffd6dbd8dc34` / v3 / `layoutlmv3_local` | 1 row; unit Cái and amounts correct; seller MST absent |
| 03 / `doc_1ed7c46a0acb` | `job_a7a117e39ab4` | 10:02:08 → 10:02:39 | `ext_5e6ae01ea5c9` / v3 / `layoutlmv3_local` | 1 row; truncated description, placeholder unit, missing item rate |
| 05 / `doc_e529ec4a8606` | `job_7652752ee63f` | 10:02:11 → 10:02:45 | `ext_296a8c95e710` / v4 / `layoutlmv3_local` | 1 invalid row; unit_price=0 and line total=1,636,363,616,363,640; header VAT still 0 |
| 06 / `doc_ce987bff240f` | `job_da1dd999acc5` | 10:02:13 → 10:02:51 | `ext_824d0356199b` / v3 / `layoutlmv3_local` | Description split into 2 rows, one zero-amount row; seller-name placeholder |

**Manifest comparison:** invoice number/date/net/total match all five; buyer MST and payment method now match all five; all five are classified GTGT. Header VAT rate is 10/10/KCT/10/10, so KCT is no longer 0.96. VAT amount matches four, with entertainment still 0 instead of 1,636,364. Seller MST is correct on 01/05/06 and deliberately empty on 02/03 instead of using buyer MST. Seller names match four after case folding; shadow image remains a placeholder. Nonempty table counts do not establish table accuracy: only 01 meets complete source/header/table review in this run. These are five synthetic fixtures, not a real-data benchmark or unseen-vendor SLA.

### Review/export safety and the exact-duplicate blocker

Stationery v4 matches the source image and manifest: seller 0312345678, buyer 0109876543, invoice 0000101, date 2026-11-15, GTGT 10%, cash payment; item `Giấy in Double A A4 80gsm & Bút bi Thiên Long`, Thùng, quantity 3 × 1M, net 3M, VAT 300k, total 3.3M, bbox `[49,553,968,619]`. No financial field or item was manually filled from the manifest.

An explicit reconciliation POST on the original stationery ID returned HTTP 200 and persisted `RULE_DUP_EXACT=FAIL`, matching **`doc_2e0b90d21ce6`** (the duplicate registered during the earlier upload-complete test). Header math/MST/VAT checks PASS; accounting is 6422/111 and the workspace-approved CoA suggestion is `asug_391845e614ee`. This duplicate is not evidence of an OCR defect and was not bypassed by force or approval.

An attempted cleanup was **rejected by automatic approval review** before execution because soft-deleting this live record was not explicitly authorized. The operator was asked separately whether to move only that audit-created copy to Trash (reversible; retain the five originals and Supabase file). Pending that answer, no delete, image approval or image MISA batch was executed. The previous XML MISA positive control remains a separate historical control, not proof of this image path.

Four erroneous originals remain `needs_review`. Actual POST exports for original entertainment returns HTTP **400 PRECHECK_FAILED**. Combined original-image precheck: five unapproved, two validation failures (duplicate stationery + entertainment math), `can_export=false`. In particular, the implausible entertainment line amount is a **remaining P1 parser-quality issue**, not a successful table recovery. A follow-up must diagnose column/numeric association and reconcile line sums; do not infer safe financial output from header math or a nonempty item array.

### Quick non-regression gates on the deployed build

| Gate | Actual result |
| --- | --- |
| 1 — health/storage | HTTP 200 healthy; PostgreSQL 37 tables; storage_backend=supabase; remote worker enabled. |
| 3 — runtime/callback | 5/5 original-ID jobs done in the 48-second batch span; current model engine and new extraction versions persisted. No observed ZeroGPU abort in this batch. |
| 4 — review/accounting | Source-correct stationery verified; duplicate FAIL retained; image approval/audit/MISA remains pending duplicate resolution. |
| 5 — period close | HTTP 200, request `e3ee83c7`, total_documents=13, can_close=false, blocking_count=13, period open. All five originals and five earlier copies are counted, plus three XML documents. |
| 5 — policy | HTTP 200, request `733ec477`; original entertainment 18M vs cap 10M → WARNING; statutory_override_allowed=false. |
| 5 — quotes | HTTP 200, request `a6da474b`; original printer total 10.4M vs baseline 10M → 4% variance/PASS; quote spread 25%. This does not verify its missing seller MST. |
| 5 — document SQL | HTTP 200, request `b9194df5`; selected XML document only, one citation, total 3.3M / VAT 300k; no workspace-total fallback. |
| 6 — tenant isolation | Separate outsider chief login 200, then extraction/file/period/policy/quotes/existing MISA download/Copilot all **403**. Admin session retained. |

No source edits were made after publishing the tested correction. Remaining accuracy and operational limits are unchanged in scope: 11 training-layout history is not unseen-supplier proof; scan/shadow/crease, seller identity, multiline association and KCT line semantics still need measured improvement and de-identified real documents before broad production/pilot quality claims.

## Historical — local correction verified before approved deployment (2026-12-09)

The following records local validation before the operator approved publication as `59906213` / HF `24e4e1b4`. The deployment and current live results are documented above; no image-to-MISA success is implied by the local replay alone.

Root causes reproduced independently:

- `_normalize_vat_rate` parsed a confidence-wrapped KCT/missing value's dict representation and returned `0.96` as a rate. Item bbox lists were also unwrapped as `[value, confidence]` and collapsed to their first coordinate. New tests before correction: **4 failed / 1 passed**.
- Actual local PaddleOCR + VietOCR on the stationery/printer images produced 80/86 tokens. Structural zones were **449/449** and **515/515** respectively: tax/gross column labels were mistaken for the footer. Captured-OCR tests added before correcting the table path: **2 failed / 5 passed**. The test-only OCR fixture is explicitly synthetic and never consulted by production code.
- Header grouping joined neighbouring columns across small horizontal gaps; stacked headers and leading/trailing description wraps were not reconstructed. Seller/buyer fallback promoted the buyer MST when OCR dropped a seller digit. The correction keeps missing seller identity absent instead of inventing its digit.

Local implementation scope: `inference/web_app/app.py`, `src/rules/heuristic_anchor_refiner.py`, `src/rules/column_table_extractor.py`, `tests/test_fp32_image_quality_regressions.py`, `tests/fixtures/fp32_ocr_tokens.json`. Caption/payment anchors retain source bboxes; KCT is kept distinct from zero rate; net/line-tax/gross columns are separate. No Rule Pack/verification/schema/auth/storage change.

Focused regression: **23 passed** (new cases plus nationwide-layout/hybrid tests). Real clean-FP32 replay on the same two captured OCR inputs and actual normalized images (not mocked model predictions): stationery now has the correct source name, unit Thùng, quantity 3, net unit price 1M, net 3M, VAT 300k, gross 3.3M, both tax identities, GTGT classification and cash payment text; printer has correct unit Cái and monetary cells while seller MST remains empty because actual OCR reads only nine digits. These are local probes, not new live results or a claim that every image is fixed.

**Post-final-source-edit QA:** Python 3.10.11, CPU two threads, isolated SQLite/storage, cloud env removed and model caches offline. App import exit 0; XML n=10, Golden E2E 4/4, digital-PDF n=30 all exit 0/all_passed=true; **325 pytest passed, 3 real-DB metadata tests deselected, 3 deprecation warnings, 224.82s**, exit 0. Both actual LayoutLMv3 short/sliding-window tests are included and pass; no checkpoint test was ignored. Node **23 passed / 0 failed / 0 skipped**, exit 0. `git diff --check` exit 0 (only an LF→CRLF advisory for the report, no whitespace errors). Test and replay evidence retained locally under `.playwright-mcp/fp32-local-correction/`, excluded from publication.

Publication requires the operator confirmation specified in the active goal before pushing changed code to GitHub/Space. Proposed GitHub scope is exactly the five implementation/test files above plus this report, README and PLAN; the independent KIE research report, screenshots, browser artifacts and model weights are excluded. HF needs only the three source files, retaining its verified model artifact and backend variable. Re-run the five existing original image document IDs after deployment rather than creating more document duplicates; retain the workspace and history. Complete a source-correct image review/audit/MISA13 test before promoting that gate.

## Latest — FP32 checkpoint deployed and five-image live rerun (2026-12-09)

**GO for checkpoint integrity and the tested remote execution path; NO-GO for uncorrected image-to-accounting acceptance.** The clean model runs on ZeroGPU and returns through authenticated callbacks, but none of these five images is fully accounting-ready. Overall Golden Flow acceptance remains CONDITIONAL. This section supersedes statements below that a clean checkpoint is still unavailable; historical runs remain intact.

### Artifact and offline gates

- Main inspected: `2800f101ccd61fa1b76f65e8c36d309df0020368`. No application source, schema, Rule Pack, production DB, GitHub branch or secret was modified in this rollout.
- Local safetensors: **503,847,324 bytes**, SHA-256 **`e2234d46649643e88fc1844e242d45f776346dc2d2ef4f02856f96dda1e1f400`**. Independent serialized scan: 216 F32 tensors, zero NaN/Inf. Independent loaded-model scan: 216 parameter tensors + one nonpersistent `position_ids` buffer, all finite, using transformers 4.36.2 / Python 3.10.11. Finite weights do not establish extraction accuracy.
- Runtime tests: `tests/test_all_in_one_sliding_window.py -v`: **2 passed**, 31.51s, no skips. Full pytest **318 passed, 3 deselected**, 163.50s, exit 0, including both model tests; the three real-DB metadata/hash tests were excluded. CPU threads clamped to two; DB/storage isolated. Node DOM/direct-upload **23 passed**, exit 0. App import, XML n=10, Golden E2E 4/4, digital-PDF smoke n=30 and diff-check all exit 0 / evaluators all_passed. These source/runtime gates preceded documentation-only updates.
- Required PowerShell packaging ran successfully in an isolated clean clone: deployment root commit `f7f286ea28d8d314f67c8ee7a0d653b2fc80a94d`; LFS object and pointer checks passed. Git transport to HF failed during fetch, so only the 12 exact model artifacts from that prepared branch were published using HF API. Existing Worker code, SDK, requirements and `.gitignore` were retained. The Hub automatically appended the model's LFS tracking line to Space `.gitattributes`; verification initially flagged this change, then confirmed it was the sole pre-existing file changed.
- HF Worker artifact revision: **[`e7ee64439828901bbbe8741b1fe31c113bc73d48`](https://huggingface.co/spaces/phatphan2005/vnextract-worker/tree/e7ee64439828901bbbe8741b1fe31c113bc73d48)**. Remote metadata confirms all 12 files, model byte size and LFS SHA-256. Weights remain untracked on GitHub main. Public Space variable `VNEXTRACT_EXTRACTION_BACKEND=layoutlmv3` was set after upload; no secret changed.
- Startup log: 03:23:13 UTC start; OCR ready 03:25:04, All-in-One prewarm at 03:25:04–05, application ready 03:25:06. Health subsequently HTTP 200, `status=ok`, `image_ready=true`, `image_error=null`, `layoutlmv3_enabled=true`, `extraction_backend=layoutlmv3`. No restart was performed merely because a probe timed out.

### Direct-upload admission, jobs and persisted model provenance

Retained workspace: **`ws_9b3b816227`**. Inputs are the five **AI-generated synthetic images**, not customer invoices, listed in `data/samples/real-invoices/manifest.json`. Hashes were computed from the local files. Upload config was `direct_signed`; all five upload-url calls returned HTTP 200 `dedup_hit`, so no new signed PUT was necessary. Each upload-complete call downloaded/revalidated the existing Supabase object and returned HTTP 201, then dispatched a new job. This proves the deduplicated direct-upload completion path, not a fresh signed-PUT transfer in this run.

Storage deduplication does **not** deduplicate document rows: `register_preuploaded_document` currently inserts a new document while returning `is_duplicate=true`. Five new records were created; original five image records and three XML records were retained. No cleanup/deletion was performed to conceal duplicates or lower the period count.

| Fixture | New document / extraction | Job | Created → callback complete (UTC) | Persisted engine / items |
| --- | --- | --- | --- | --- |
| 01 stationery | `doc_2e0b90d21ce6` / `ext_32142a96e8a7` | `job_762fe6988662` | 03:26:42 → 03:27:06 (24s) | `layoutlmv3_local` / 0 |
| 02 printer | `doc_672e43ee66ae` / `ext_aeed6d38dd7b` | `job_17e1ccb70e49` | 03:27:21 → 03:27:45 (24s) | `layoutlmv3_local` / 1 |
| 03 education | `doc_e6e572ce1acc` / `ext_afc188df973a` | `job_aedff72e1a88` | 03:27:31 → 03:27:53 (22s) | `layoutlmv3_local` / 1 |
| 05 entertainment | `doc_61bfa9d644d4` / `ext_106954eb34a8` | `job_b31e2c172bc6` | 03:28:10 → 03:28:31 (21s) | `layoutlmv3_local` / 0 |
| 06 crease/shadow | `doc_f97acfe84602` / `ext_5480368650d4` | `job_6770d653b985` | 03:28:20 → 03:28:41 (21s) | `layoutlmv3_local` / 0 |

All five jobs: HTTP 200 on polling, `done`, progress 100, attempts 1, no error message. Extraction API confirms engine both in the persisted `engine` column and `raw_json.extraction_engine`; callback admission is HMAC-protected by the existing protocol. This is one warm smoke run, not a sustained-load/cold-start SLA or independently captured wire-level signature audit. An initial concurrent extraction read timed out; the same completed jobs were re-read successfully, without re-dispatch.

### Every manifest field compared (raw extraction, no manual correction)

Fixture order below is 01 / 02 / 03 / 05 / 06. Match counts are confined to these five synthetic samples and do not represent a model benchmark.

| Manifest field | Expected values | Persisted values / result |
| --- | --- | --- |
| invoice_number | `0000101 / 0000205 / 0000312 / 0000518 / 0000622` | All five match, preserving leading zeroes. |
| invoice_date | `2026-11-15 / 18 / 20 / 22 / 24` (all November 2026) | All five match as ISO dates. |
| net_amount | `3,000,000 / 9,454,545 / 8,500,000 / 16,363,636 / 6,000,000` | All five match numerically. |
| total_amount | `3,300,000 / 10,400,000 / 8,500,000 / 18,000,000 / 6,600,000` | All five match numerically. |
| vat_amount | `300,000 / 945,455 / 0 / 1,636,364 / 600,000` | `300,000 / 945,455 / 0 / 0 / 600,000`; entertainment fails. |
| vat_rate | `10% / 10% / KCT / 10% / 10%` | `10 / 10 / 0.96 / 10 / 10`; four numerically equivalent rates, KCT fails categorically. |
| vendor_tax_id | `0312345678 / 0314444444 / 0315555555 / 0311111111 / 0318888888` | `0312345678 / 0109876543 / 0109876543 / 0311111111 / 0318888888`; printer/education incorrectly use buyer MST. |
| buyer_tax_id | `0109876543` for all five | Correct on 01/05/06; empty on 02/03. |
| vendor_name | Names in manifest, respectively stationery / Alpha / education academy / VIP restaurant / digital-infrastructure company | 01 and 05 exact; 02/03 match after case folding only; 06 is placeholder `Đơn vị phát hành (Cần đối chiếu)`, fails. Not claimed as five exact matches. |
| payment_method | `Tiền mặt / TM`; `Chuyển khoản ngân hàng (TM/CK)`; `Chuyển khoản`; `Chuyển khoản`; `Chuyển khoản` | Empty on all five; fails. |

Additional source-image checks: all five are labelled `HOA_DON_BAN_HANG` although they depict GTGT invoices; buyer names retain label fragments and addresses are missing. Printer has the correct item description/quantity 1/net price 9,454,545/VAT 945,455 but unit `ĐVT` instead of source `Cái`. Education has truncated description `1 kế toán thuế doanh nghiệp 2026`, unit `ĐVT` instead of `Khóa`, and item rate `0` instead of KCT. Source 01 contains one combined stationery row (quantity 3, price 1M), but no item was persisted. None of the five raw outputs meets full source/header/table fidelity. Two nonempty item lists are an improvement over the historical zero-item run, not proof of correct table extraction or attribution of the gain solely to the model rather than the hybrid parser.

### Gates 1 and 4–6, export safety and positive control

| Check | Result / measured evidence |
| --- | --- |
| Gate 1 | Vercel health HTTP 200, healthy, PostgreSQL **37 tables**, remote_worker_enabled=true, storage_backend=supabase; upload config `direct_signed`. Web App correctly has no local model weights. |
| Image export precheck | HTTP 200, five candidates, five unapproved, one failed validation, `can_export=false`. All five remain `needs_review`. |
| Hard-block actual export | POST exports with new entertainment image: HTTP **400 `PRECHECK_FAILED`**, one unapproved + one arithmetic FAIL. No image batch was created and no force bypass was attempted. |
| November close completeness | HTTP 200, request `ccbde3f9`, **13 documents**, 10 unapproved image records, 12 blockers, `can_close=false`, period open. All five new document IDs are included. |
| Policy / quotes | New entertainment image: HTTP 200 WARNING, request `bb9d3e37`, 18M vs 10M, statutory_override_allowed=false. New printer image: HTTP 200, request `e8c90be8`, spread=25%, 10.4M vs 10M gives 4% variance/PASS. Existing policy/quote records retained. |
| Bank reconciliation regression | GET reconcile HTTP 200; XML `doc_2126f132ed45` remains matched to `btx_30151ff51ad1`, amount 11M, score=1, non_cash_verified=true, rule_status=PASS. No new bank import/match was fabricated for the incorrect image identities. |
| Document-scoped SQL | HTTP 200, request `61b4db9b`, one invoice / 3.3M total / 300k VAT, exactly one citation to `doc_efab23295974` in the retained workspace, abstained=false. No workspace-wide fallback. |
| Tenant isolation | Separate outsider chief login HTTP 200; new-image extraction, original file, November checklist, new-image policy and RFQ compare each HTTP **403**. Admin session retained. |
| Review/export positive control | Source XML `01_hd_gtgt_hop_le_duoi_5tr.xml` compared with current extraction v2 and its two items; explicit admin review HTTP 200. Audit API HTTP 200 exposes `aud_129266a860d8`, REVIEW_APPROVE at 03:33:52 UTC, admin, extraction `ext_d25e9c5d83e9` v2. Comment acknowledges the synthetic near-duplicate warning and explicitly excludes the five new image outputs from acceptance. Export POST HTTP 201, batch `exp_61339ec25e0c`. This is an XML control, **not** a successful image-to-MISA test. |
| Actual downloaded MISA | Authenticated download **302**, Cache-Control `no-store`, signed object **200**, 6,013 bytes, SHA-256 `62132770a62799ff2d48096cee9b04554ed888302645fc8ec7cb6cbc41168074`. Read-only workbook inspection: `MISA_SME_2024`, **13 columns**, two item rows + total row; quantities 5/1, prices 400k/1M, net 2M+1M=3M, VAT 200k+100k=300k, rates 10/10, account `6422; 111`. This checks generated-file structure/content, not import into installed MISA software. XML header VAT rate/payment method remain absent, so this does not close every VAT-report/header-field limitation. |

### Remaining quality gate and bounded next work

1. **P1 — raw image quality remains NO-GO:** seller/buyer confusion, missing/incorrect line-item cells, KCT vs 0%, missing payment method and invoice-type errors. No image was approved to make acceptance appear green. A source-correct image approval → MISA13 demonstration remains outstanding; XML positive control must not substitute for that requirement.
2. **P1 — confidence semantics:** printer/education seller MST is marked GREEN because it has 10 digits despite belonging to the buyer; printer confidence_score=1 and arithmetic PASS do not establish identity correctness. The stationery analyst summary also overstates readiness despite missing items. Keep human review mandatory; measure false-green on semantic truth rather than format/math checks alone.
3. **Next model/data iteration:** preserve the clean FP32 artifact and frozen evaluation split. Diagnose actual OCR tokens/bboxes against labels, then add supplier-held-out layouts, multi-line item rows, seller/buyer identity, KCT/0%/multi-rate, and photographed skew/shadow/crease examples. Train only on Kaggle/Colab, not the i3. Re-evaluate field exact-match, row/cell fidelity, correction burden, false-green and p50/p95 separately for XML, digital PDF and scanned images; use >=30 de-identified real documents as an initial pilot gate, not an SLA claim. The 11-template training history does not demonstrate unseen MISA/VNPT/Viettel/BKAV generalization.

No application code was changed or pushed in this rollout. README/PLAN record deployed checkpoint/runtime evidence without promoting overall image Golden Flow to `live accepted`. No real `data/app.db` access occurred; no DB seeding, credentials reset or model weights committed to GitHub main.

## Latest — both code P1 blockers closed, offline + live verified (2026-12-08)

**GO for these two code fixes.** This supersedes the period-completeness and document-scoped SQL blockers in the historical sections below. Overall image-to-accounting acceptance remains **CONDITIONAL**: the five images still need OCR/item/MST/tax quality improvement, a clean Kaggle-trained LayoutLMv3 checkpoint and subsequent evaluation. No production-ready or new model-quality claim.

Implementation commit: **8c91c76a2d33bfffee6e7cb5ad9e39c7503af005**, pushed to main. [GitHub CI run 48011483005](https://github.com/philipsgn/vn-invoice-extractor/actions/runs/48011483005) completed successfully before probing. [Vercel deployment 9DokimMBJxwNaBNmhctsSF1zWGRs](https://vercel.com/tanphat260705-3771s-projects/vn-invoice-extractor/9DokimMBJxwNaBNmhctsSF1zWGRs) succeeded for that exact commit. Tests below ran on [Vercel Production](https://vn-invoice-extractor.vercel.app), using admin session and the retained workspace ws_9b3b816227. HF Worker/model configuration was not changed in this correction.

### Direct production evidence after deployment

| Check | Result | Evidence |
| --- | --- | --- |
| November checklist | PASS | 2026-12-08 07:34:04 UTC: HTTP 200, request c85e9b44, total_documents=8, can_close=false, blocking_count=6. All five image IDs are UNAPPROVED_DOCUMENT; the additional blocker is the retained failed arithmetic validation. |
| Close refused; period remains open | PASS | POST /periods/2026-11/close with new key p1-8c91c76a-blocked-november: HTTP 400 PERIOD_BLOCKED, request ca242bc7. Subsequent GET: period_status=open, total_documents=8, can_close=false. |
| Document-scoped SQL JSON | PASS | POST /copilot/query with the exact reported Vietnamese question, scope_type=document, scope_id=doc_efab23295974: HTTP 200, request c2c1eab3. Answer says one invoice, total 3,300,000, net 3,000,000, VAT 300,000; exactly one citation, document_id=doc_efab23295974 and workspace_id=ws_9b3b816227. |
| Both SSE aliases | PASS | Browser stream reads for /rag/chat and /copilot/chat reached done=true, HTTP 200, intent ANALYTICS_SQL, abstained=false, same 3.3M/300k answer and exactly the same single document/workspace citation. Initial whole-response API-client reads timed out; final verification consumed the terminal SSE event instead of waiting for the connection to close. |
| No document → no workspace fallback | PASS | /copilot/query missing scope_id: HTTP 200, request 8d68e8f1, abstained=true, INVALID_DOCUMENT_SCOPE, citations=[]. |
| Unsupported document SQL | PASS | Document-scoped Top nhà cung cấp: HTTP 200, abstained=true, UNSUPPORTED_DOCUMENT_ANALYTICS, citations=[]. Other unsupported/unknown SQL subtypes are covered offline. |
| Cross-workspace document scope | PASS | Authenticated request to ws_default with scope_id=doc_efab23295974 (which belongs to ws_9b3b816227), via /copilot/chat: HTTP 200 terminal event, abstained=true, DOCUMENT_NOT_FOUND_IN_WORKSPACE, citations=[]. |
| Outsider rejected on every query alias | PASS | chief@vnextract.vn login HTTP 200; POSTs against ws_9b3b816227 via /copilot/query, /rag/chat and /copilot/chat each HTTP 403. Separate context; admin session retained. |

The five legacy image dates were not rewritten or re-extracted to obtain the eight-document result. No image was approved/exported, no period was closed, no accounts/secrets were changed. New-save/manual-date-edit normalization and provenance retention are verified by isolated persistence/audit tests; no live field mutation was performed solely to demonstrate normalization.

Scope: only the two code blockers identified below (period date coverage and document-scoped SQL analytics). Image OCR quality remains a separate unresolved blocker; a clean LayoutLMv3 checkpoint must still be retrained/evaluated on Kaggle before any new model-quality claim.

Before deployment, the existing production app was re-probed: November checklist HTTP 200, total_documents=3, can_close=true; document-scoped total-expense question returned **69,900,000 VND over eight documents**, with citations to other documents. This confirms the defects against current live data, not just old report text.

TDD evidence: after correcting a fixture setup error (missing required file_size), the new regression file produced **12 failed, 2 passed** on the original source: period count 3 instead of 8, non-ISO persistence, all three API aliases returning workspace totals, missing scope falling back to workspace, unsupported SQL intents not abstaining, and citations ignoring aggregate filters. Fixes then passed the focused suite; additional negative API/date probes bring the new suite to **18 cases**.

Implementation:

- Shared stdlib date normalization runs before validation/persistence, and on manual invoice_date edits. Valid dates become YYYY-MM-DD; original raw_json evidence is retained, normalized source date is recorded in provenance, and manual date input is retained in the audit diff. Missing/invalid dates are not fabricated. No schema/backfill or live extraction mutation.
- Period SQL accepts existing DD/MM/YYYY and ISO TEXT dates using portable parameterized LIKE predicates; created_at remains a TIMESTAMPTZ-compatible bounded range. Tests include eight in-period documents, an out-of-period document, another tenant and a soft-deleted document, with close blocked and no snapshot created.
- TOTAL_EXPENSE applies workspace_id AND document_id to both totals and citations through the same filtered query source. Missing document scope abstains; deleted/foreign documents abstain. Every other document-scoped SQL subtype explicitly returns UNSUPPORTED_DOCUMENT_ANALYTICS instead of querying the workspace. Workspace-scoped behavior remains available. JSON /copilot/query and both SSE aliases /rag/chat and /copilot/chat are covered, including cross-workspace 403.

Final offline checks after the last source/test edit: app import exit 0; XML n=10, isolated E2E 4/4 and synthetic digital-PDF n=30 all all_passed=true; **316 pytest passed, 3 real-DB metadata tests deselected**, 71.26s, one dependency deprecation warning; **23 Node passed**; git diff --check exit 0. Python 3.10, two CPU threads, cloud variables removed, HF/transformers offline, isolated temporary DB/storage; real data/app.db untouched. Rule Pack, Workslop Guard, migrations and dependencies unchanged. Only related source/tests and this report are authorized for commit; screenshots/browser logs/skills remain excluded.

## Direction A verdict before the P1 correction — 2026-12-08 10:08 Bangkok

**CONDITIONAL GO for the OCR/rules infrastructure demonstration; NO-GO for full accounting-product live acceptance or unattended use with real SME data.** This section supersedes historical pending-approval and runtime-failure statements below. The requested live probes have been executed, including a final five-image batch. Passing job delivery does not establish OCR field/item accuracy.

Source `f6cc54985cfcec873037cd08411e7c92abb1f5c4`: Vercel deployment `CMSsTMsy7gAmew6KfKDeNmJWEbJ6` succeeded; GitHub Actions run `47975912795` succeeded. HF Worker revision `0e653b824f3319455debe90a8b438e796ef579ce` is RUNNING on ZeroGPU. Health: HTTP 200, status=ok, image_ready=true, extraction_backend=ocr_rules, layoutlmv3_enabled=false. PaddleOCR + VietOCR + existing rule parsers are used; Rule Pack 2026 remains in the Web App. LayoutLMv3 retraining and loading a clean checkpoint remain a later stage.

### Gates 3–6: measured outcome

| Gate | Result | Live evidence |
| --- | --- | --- |
| 3 — remote extraction and persistence | PASS transport/runtime; FAIL accounting-ready image output | Final batch 5/5 jobs done/progress=100, engine=ocr_rules persisted through signed callbacks. No GPU/native failure in this batch. All five image extractions still have zero line items and some incorrect fields; they remain needs_review. |
| 4 — review, audit and bank reconciliation | PASS XML path; CONDITIONAL image path | XML v2 explicitly approved by admin; audit API exposes REVIEW_APPROVE event aud_e3268a8abe6a with extraction_id ext_d25e9c5d83e9/version=2. XML 0000102 is matched to btx_30151ff51ad1 for 11,000,000, score=1, non_cash_verified=true, Rule PASS; cash XML warning retained. Shadow image export precheck can_export=false and POST export HTTP 400 PRECHECK_FAILED. A repeat reconcile POST exceeded the client observation timeout; its outcome was checked by GET rather than assuming success or blindly retrying. |
| 5 — P1–P2.3 | PARTIAL / blockers below | CoA rule/suggestion persisted; meals policy warns at 18M vs 10M with statutory_override_allowed=false. Two RFQ quotes have spread=25%; actual printer invoice 10.4M vs lowest quote 10M gives variance=4%, PASS at 5% tolerance. Period close/replay/reopen was exercised on the three XML documents, but mixed date formats exclude image documents. RAG content lookup has two correctly scoped citations; unrelated question abstains. SQL analytics ignores document scope. Dedicated approved-monthly spending is not independently live accepted through an exposed endpoint. |
| 6 — MISA, authentication and isolation | PASS tested paths | Downloaded MISA exp_2a79544ccfad has 13 columns and correct 3M net/300k VAT. Outsider chief login succeeds, then seven workspace endpoints all return 403 (extraction, original file, MISA download, period checklist, policy check, quotes, Copilot). Anonymous policy/checklist/Copilot return 401. No corrupt image output was approved or exported. |

### Final five-image batch on the same Worker revision

All times UTC on 2026-12-08. Files are **AI-generated synthetic fixtures**, despite the legacy directory name `data/samples/real-invoices/`; not real customer invoices. No inference output was seeded from the manifest.

| Fixture | Document | Job | Created → completed | Result |
| --- | --- | --- | --- | --- |
| 01 — stationery 3.3M | doc_a197e03d8955 | job_331493c1cb4d | 03:07:29 → 03:07:52 | done; v3; number 0000101; net 3M, VAT 300k, total 3.3M; no items |
| 02 — printer 10.4M | doc_198f9a02c70f | job_36a61413c877 | 03:07:33 → 03:07:59 | done; v2; number 0000205; amounts match manifest; seller/buyer tax identity wrong; no items |
| 03 — education KCT 8.5M | doc_1ed7c46a0acb | job_ccfd88a33910 | 03:07:35 → 03:08:05 | done; v2; number 0000312; total 8.5M; KCT misrepresented as rate 0.96; seller tax identity wrong; no items |
| 05 — entertainment 18M | doc_e529ec4a8606 | job_05f4b99c289e | 03:07:37 → 03:08:11 | done; v3; number 0000518; VAT wrongly 0; arithmetic FAIL correctly retained; no items |
| 06 — crease/shadow 6.6M | doc_ce987bff240f | job_55809905330a | 03:07:40 → 03:08:17 | done; v2; number 0000622; net 6M, VAT 600k, total 6.6M; vendor name needs correction; no items |

All five invoice numbers now match the fixtures; this is not a claim of complete extraction accuracy or long-duration reliability. The final batch spans 48 seconds from first creation to last callback. The measured successful batch validates the Thread-object ownership fix after earlier failed attempts; it does not erase those attempts.

### Remaining acceptance blockers and next bounded work

1. **P1 — image accounting quality**: zero line items in 5/5; seller/buyer MST assignment and KCT/VAT errors above. Improve parser/table handling against actual OCR output and preserve evidence for manual correction before accepting image-to-MISA. Keep current needs_review/export block. No claim of real-document benchmark quality.
2. **P1 — period completeness** (`src/services/period_close_service.py:79`): month filter uses invoice_date LIKE 'YYYY-MM%', while persisted OCR dates are DD/MM/YYYY. November checklist reports only three XML documents and can_close=true despite five unreviewed November images. Normalize dates on ingestion and cover existing date formats in the checklist; prove all eight documents are included and close is blocked before releasing period close for this mixed dataset. Period is left open.
3. **P1 — document-scoped SQL analytics** (`src/rag/copilot_engine.py:137`): prompt "Tổng tiền thanh toán và thuế GTGT của hóa đơn này là bao nhiêu?", scope_type=document, scope_id=doc_efab23295974 returned workspace total 54.8M over six invoices with five other document citations, rather than the selected 3.3M invoice. CONTENT_VECTOR respects document scope; ANALYTICS_SQL does not pass a document filter. Add filter enforcement for every SQL intent or abstain for unsupported scope, then test both API entrypoints. This probe did not reveal cross-workspace disclosure.

Additional P2 follow-ups: CoA suggestion still references the old extraction version after re-extraction; regenerate/version-pin suggestions. XML header VAT rate remains blank, so the VAT-report header-rate defect is still open even though MISA line rates and tax totals now match source. Native OCR batch success is a smoke test, not sustained-load or cold-start SLA proof. Live chief/accountant permission evidence earlier in this report predates this rollout; current mutation probes use admin and are not falsely labelled chief tests.

Notebook completion: FP32, gradient clipping, nonfinite loss/logit/state checks, pre-save validation forward, opt-in secret-backed Model Hub publication, and six unit tests are implemented. No Kaggle training or clean checkpoint publication was performed here. Final source regression: **298 passed, 3 real-DB metadata tests deselected**, 23 Node passed, all three evaluators pass, app import and diff --check exit 0. Sliding-window corrupt local checkpoint tests remain excluded explicitly. DB/storage tests used isolated temporary paths; no real data/app.db was read or written. Tracked source is clean after commits; browser logs/screenshots/skills and model weights are excluded from main commits. A real source-image preview loaded in the live Inspector; screenshot retained locally under .playwright-mcp/, not published as evidence of correct OCR.

## Runtime follow-up — 2026-12-08 09:45–09:54 Bangkok

Further retry on `bc7f64f3` completed KCT (`job_e206e5da7d4f`) and shadow/crease (`job_52491a949f91`), but printer failed again during a three-image batch (`job_f7811036b68a`), while stationery and entertainment completed. Numeric thread IDs in the initial ownership guard can be reused after a thread exits; the guard now retains the actual Thread object plus PID. A deterministic regression probe simulates the same numeric ID for two distinct Thread objects, fails before this change and passes afterward. Final rerun after this source edit: **298 passed, 3 deselected, 63.03s**, Node 23/23, app import + three evaluators all exit 0; diff --check 0. This is a cache-ownership correction, not yet a claim of stable live batch OCR.

Main `2e29f331` is deployed on Vercel (deployment `GGfC4qgCpdukqinQ3kx3dBQhutQM`), with GitHub CI run `47972177396` completed successfully. HF revision `e157c266a556923e02d23a3d37e795e227b14407` is RUNNING, health HTTP 200/status=ok, image_ready=true, extraction_backend=ocr_rules, layoutlmv3_enabled=false. Packaging originally silently omitted the VietOCR weight because the Space's `.gitignore` excludes models/ and *.pth. A Space-only exception now permits exactly models/vietocr/vgg_transformer.pth; remote metadata confirms 151,815,373 bytes. No weights were added to GitHub main.

Real remote image execution now reaches OCR, rule parsing and authenticated callback: `job_103e8b186b2d` (stationery image) completed, with ~5.5s pipeline time and ~21s end-to-end. Printer `job_3eb547ab5e79` and entertainment `job_e908d4e8f4a3` also completed. KCT `job_8b11db802576` and shadow/crease `job_b66b959bbc16` failed with a new, concrete Paddle native predictor error: RuntimeError: could not execute a primitive. These are NOT accepted as successful OCR. Fields need human correction (wrong invoice number from form label, missing items, tax fields); job done is not equivalent to accounting-ready.

Follow-up source correction gives Paddle predictors explicit process/thread ownership and rebuilds them from cached models in the actual ZeroGPU executor, with MKLDNN disabled and two CPU threads. It also excludes the form-number label from invoice ID matching and fixes a percent-token regex boundary. Two regression probes failed before this patch and pass afterward. After the last source edit: app import, all three evaluators, **298 pytest passed / 3 real-DB metadata tests deselected**, **23 Node tests passed**, diff --check exit 0. Temporary DB/storage only; no data/app.db access. Live retry of this follow-up remains pending below.

XML v2 job `job_a2d5ab32c3e9` completed and persisted line VAT 200,000 + 100,000. Admin explicitly reviewed version 2 before export. Downloaded MISA batch `exp_2a79544ccfad` (6,013 bytes, SHA-256 `2747355cda72536e81ae65dc63a060ae3e5e876a6e1671b2699b65eb55897f8f`) was read back: exactly 13 columns, quantities 5/1, unit prices 400,000/1,000,000, net total 3,000,000, VAT total 300,000, line tax rates 10/10, accounts 6422;111. Original XML header VAT rate remains blank; the earlier VAT-report header-rate defect is not claimed fixed. This is structural/value verification of synthetic data, not import acceptance by an installed MISA system.

## Direction A — OCR/rules acceptance + guarded Kaggle retrain (2026-12-08)

The operator explicitly selected parallel Direction A and clarified authorization to push/deploy after green checks. The prior deployment-approval and clean-LayoutLMv3 dependencies below are superseded for this acceptance mode: **current image acceptance uses real PaddleOCR + VietOCR + the existing rule-based parsers, not LayoutLMv3**. The corrupt checkpoint remains excluded. Clean LayoutLMv3 retraining/benchmarking/loading is a later, separately evidenced step, not a prerequisite falsely represented as done today.

Pre-deployment implementation: HF defaults to `VNEXTRACT_EXTRACTION_BACKEND=ocr_rules`; ModelManager skips all LayoutLMv3 prewarming, Stage 3 skips model inference, and a direct All-in-One load is explicitly refused. Existing local default remains layoutlmv3 unless opted in. Real OCR tokens/boxes feed InvoiceExtractionEngine, HeuristicAnchorRefiner and ColumnTableExtractor; Rule Pack 2026 stays in the Web App. Backend provenance is returned/persisted as ocr_rules, with heuristic scores identified as uncalibrated. Printed invoice numbers preserve zeroes while the prior canonical matching value remains separately available. Line VAT/rate/payment fields survive flattening. No fake OCR, NaN repair, TLS bypass or statutory-rule change was introduced. ADR-041 records this decision.

Notebook `kaggle/kaggle-train-all-in-one-layoutlmv3.ipynb`: fp16=False, bf16=False, max_grad_norm=1.0, logging_nan_inf_filter=False. A guarded Trainer checks loss/logits/gradients and post-optimizer state; every save checks all parameters/buffers plus a real validation forward before writing. Final artifact is checked again before optional HF Model Hub upload using Kaggle Secrets HF_TOKEN. Upload is disabled by default and returns a revision to pin. No local training or new checkpoint quality claim. Notebook test-first evidence: 5 failures before implementation → 6 passes, with clean/nonfinite save and publication probes; tiny real-PyTorch forward probes also distinguished NaN parameter, Inf buffer and NaN logits. Eleven non-shell code cells compile; notebook has no stored output cells.

Final pre-deployment regression after the last source edit: **296 passed, 3 deselected**, one dependency deprecation warning, 62.90s; sliding-window corrupt-checkpoint tests excluded as stated earlier. Node **23 passed**, no failures/skips. Import and XML n=10 / isolated E2E 4/4 / digital-PDF n=30 evaluators all exit 0/all_passed; diff --check exit 0. Temporary DB/storage used, two CPU threads, no real data/app.db access. OCR-mode startup/model-load guards were first observed failing, then passed. An additional real deterministic postprocessor probe uses synthetic PDF text and does not claim scan OCR performance. Existing nationwide-layout test assertions were preserved. Independent read-only peer review found no concrete code blocker; actual ZeroGPU and five-image results remain unproven until the deployment/runtime checks below are performed.

## Latest deployment verification — 493f2631, 2026-12-08

**Full live verdict remains NO-GO (image runtime and line-tax producer pending).** The exact ten approved files were committed as `493f2631f7da23d363eaefd15078e3c11c9371dd` and pushed to origin/main; screenshots, browser logs and skills were excluded. Vercel commit status is success, deployment `D2z2AEQENTokXsDSCyPebLaBAhjz`. GitHub CI run `47962828891` (run 7) completed success. The source repair is deployed to the Web App; the separate HF follow-up described below is not deployed.

| Gate | Post-deploy evidence / remaining limit |
| --- | --- |
| 1 — Runtime/storage | At `2026-12-08T01:43:18Z` (08:43 Bangkok), health 200 healthy, PostgreSQL 37 tables, serverless=true, storage=supabase, remote worker enabled; upload-config 200 direct_signed. |
| 2 — Workspace/access | Original retained workspace and invited chief/accountant memberships preserved. Current live tests below use admin, a permitted chief+ actor; they do not newly prove chief/accountant login after this deployment. Earlier membership and role-denial results remain separately dated evidence. |
| 3 — Review/reconcile | POST reconcile/run now 200, processed 3. XML2 (11M) matched `btx_30151ff51ad1`, Rule Pack PASS, non_cash_verified=true. XML1 below threshold PASS; XML3 stays WARNING, non_cash_verified=false. No 500 from the former `IS NOT $2` query. Both remaining synthetic invoices reviewed via admin (200), with explicit acknowledgement that the cash warning is retained and review does not establish VAT deductibility. Existing bank rows still have blank references from the earlier import; no duplicate import/data overwrite was used to claim repair. |
| 4 — Images | Existing five jobs remain terminal failed with GPU task aborted. No new image retry after diagnosing broken startup and invalid local checkpoint. |
| 5 — Governed CoA / period-close | XML1 suggestion now 200, `WORKSPACE_APPROVED_VENDOR_RULE`, confidence 0.92, debit 6422/credit 111, linked to admin's approved rule. November checklist after review has 3 documents, zero blockers, one retained cash-payment warning. Actual close, same-key replay, reopen with reason, and same-key replay after reopen all return 200; detailed IDs below. Expense-policy over-limit/printer quote scenarios still await image extraction. |
| 6 — Export | MISA re-export 201 (`exp_ddacab5bcfb1`), followed by VAT 201 (`exp_bd3dd52284ad`); transaction-guard contradiction resolved. Both downloads 302/no-store → Supabase 200. MISA has 13 columns and correct quantity/prices/subtotals after numeric fix, but line VAT remains 0 from old Worker-produced persisted rows. Financial export is **not fully accepted** until Worker producer is updated, XML re-extracted/reviewed and tax cells verified. |

### Post-deploy workbook inspection

- New MISA SHA-256: `a4b2a654c3455b8bb4402f547b20602b1587a13493e519a522586a1c18ebf7a6`. Sheet MISA_SME_2024: H2=5, I2=400,000, J2=2,000,000; H3=1, J3=1,000,000; J4=3,000,000. Accounts reflect accepted workspace rule (`6422; 111`). L2:L4 remain 0 and are not accepted as correct tax.
- VAT report SHA-256: `9807f781a566858b664e7266369c84468496d13f9bcd0b5a46760f1dace23bc0`. Row 6 and total row 7 contain net 3,000,000 and VAT 300,000. Displayed rate remains 0 from empty header rate; no claim of fully corrected tax semantics or MISA import into a real accounting installation.

### Live period workflow (nonempty November period)

Closed `per_bf15b16fdfc8` with three reviewed documents and one acknowledged statutory warning. Snapshot `psnap_5e2f9a24a8df`, hash `32a86fd0290c5cbe438149992a2a7fca483d848727c1dfbef1d8ddf647331c96`. Same-key replay returns the identical snapshot and idempotent_replay=true. Reopen with explicit reason returns open. Replay of the original close key afterward returns current_period_status/status=open, snapshot_status=closed and the same snapshot ID; final checklist confirms period still open. This tests the actual nonempty period, not an empty-period substitute. Direct audit-table inspection or a live count query was not performed, so immutable audit rows/snapshot count are not independently attested beyond API responses and offline regression.

### HF root-cause evidence and prepared follow-up

Supplied container log proves the expired TLS certificate at `vocr.vn` prevents remote VietOCR configuration loading during startup. Model startup fails and is swallowed by the old entrypoint. Image logs reach Stage 1, then stall before Stage 2 completes and are killed for exceeding ZeroGPU duration. Source acquires an outer parent inference RLock before calling a separately executed ZeroGPU function that acquires the same lock; offline probe reproduces the lock obstruction and tests removal of the parent hold. No TLS verification bypass, fake OCR or increased duration is used.

Additional model integrity scan (read-only, CPU threads=2):

- LayoutLMv3 safetensors: 503,847,324 bytes, all 216 floating tensors checked; `classifier.out_proj.weight` shape [49,768] contains **4 NaN**, no Inf. No other nonfinite tensor found. No local LFS backup or alternate model repo was found through the configured HF account. A clean trained checkpoint is required; NaNs were not filled or silently masked.
- VietOCR: 151,815,373 bytes; loaded using restricted weights-only CPU loading, 302 state tensors, no nonfinite floating tensors.

Prepared local Worker follow-up files: `deploy/hf_space_app.py`, `src/pipeline/orchestrator.py`, `src/run_ocr.py`, `configs/ocr/vgg_transformer.json`, `tests/test_hf_worker_runtime.py`. Changes bundle trusted local OCR configuration, require local VietOCR weights, remove the outer lock across the process boundary, serialize GPU admission in the parent, expose image readiness and reject image/PDF jobs with 503 IMAGE_RUNTIME_NOT_READY after startup failure while keeping signed XML jobs available. Five focused runtime tests cover config-without-remote-loader, concurrency, readiness, degraded-image rejection/XML allowance and the parent-lock boundary. Tests do not establish successful real GPU execution.

After the final Worker source/test edit: app import, XML n=10, isolated E2E 4/4, digital-PDF n=30 all exit 0/all_passed; **286 pytest passed, 3 real-DB metadata tests deselected**, sliding-window checkpoint excluded; **23 Node passed**; diff --check exit 0. One dependency deprecation warning; full pytest 60.44s. All DB tests used temporary paths. Short `.audit_worker_fix` directory cleaned.

### Explicit remaining approval / model dependency

An attempt to deploy the three Worker source files, bundled config and validated VietOCR weight to `phatphan2005/vnextract-worker` was **rejected before execution by automatic approval review**: the ten-file approval applied to main, and uploading five exact payloads including a ~152MB checkpoint to HF requires separate approval for that deployment/data transfer. No HF commit/upload was made; do not bypass this rejection. The exact five payloads were presented for operator approval. The corrupt LayoutLMv3 checkpoint is excluded from the requested upload. A separate request for a clean trained checkpoint (local path or HF model repo/revision) is pending. Neither approval nor a working checkpoint is inferred from restarting the goal. Main's approved ten-file push and Vercel verification are complete; the remaining Worker follow-up stays local pending these dependencies.

## Approved deployment follow-up — 2026-12-08

Operator explicitly approved committing/pushing the nine tested source/test files plus this report (ten total), excluding screenshots/browser logs/skills. This supersedes the pending-approval wording in the historical sections below.

The supplied HF container log establishes a concrete OCR startup failure: VietOCR `Cfg.load_config_from_name` requests `https://vocr.vn/data/vietocr/config/base.yml`, whose TLS certificate is expired. `OCRRunner` initialization fails, `ModelManager.load()` raises, and the Space entrypoint catches that error and continues serving XML/health. Image jobs reach Stage 1, log entry into local extraction, then exceed the ZeroGPU requested duration and abort before Stage 2 completion. The absence of Stage 2 progress plus the outer/inner inference locks warrants a separate process-boundary lock check. Certificate failure is proven; a complete causal explanation for every GPU abort still requires reproducing/fixing the execution path. Do not disable TLS verification or substitute dummy OCR. Worker repair must ship trusted local configuration/model artifacts and validate readiness before declaring image acceptance.

## Latest result — HMAC repaired, 2026-12-08 07:40–07:56 Bangkok

**NO-GO for full live acceptance.** Shared-secret repair is verified by three completed XML jobs and persisted extraction results. Testing then exposed application defects and unsuccessful image inference. Local fixes below pass offline regression but have **not** been committed, pushed or deployed. They do not change the observed live verdict. This section supersedes earlier configuration blockers.

Workspace retained: **Live Acceptance 2026-12-07**, `ws_9b3b816227`. Current committed main remains `bc3479a1`. Test actions used authenticated application APIs and supplied synthetic samples; no real `data/app.db`, direct cloud SQL, secret changes or model training were used.

| Gate | Result | Current authoritative evidence |
| --- | --- | --- |
| 3 — XML → Rule Pack → review/bank | PARTIAL / FAIL overall | Worker health 200 at `00:40:55Z`. XML jobs below all `done`, progress 100, attempts 1, no error; extraction GETs 200 with invoice/amounts matching the three samples. First XML Rule Pack PASS below 5M; other two WARNING pending bank proof. Admin review of first XML 200; audit GET 200 contains `REVIEW_APPROVE` (`aud_386810a8c975`). Reconcile POST returns 500 PostgreSQL syntax error at `id IS NOT $2`, preventing match/CoA integration. Existing bank references were also lost by auto-mapping. |
| 4 — 5 JPGs, Storage, Worker, callback | FAIL | All five direct-upload completions returned 201 and created separate documents/jobs. All five jobs were accepted into remote processing (attempts 1), then each finished `failed` with `GPU task aborted`; polling consistently returned 200. No image extraction, bounding-box accuracy or successful image callback is claimed. Samples are AI-generated synthetic images, not real SME data. |
| 5 — P1–P2.3 | PARTIAL / incomplete | Governed CoA rule approval 200, accepted=true, server actor admin; latest document suggestion remains null because reconcile failed. Internal expense-policy check on XML1 200 PASS, one policy checked, `statutory_override_allowed=false` (not an over-limit case). Document-grounded RAG 200, 4 citations all in this workspace/document, `evidence_verified=true`, masked MST; unrelated document-scoped question 200, abstained=true, zero citations, `INSUFFICIENT_SOURCE_EVIDENCE`. November checklist 200 reports 3 documents, 2 blockers and 2 Rule Pack warnings; no successful close/reopen or complete approved-spend test. Printer quote/invoice and meal-policy violation checks remain blocked by image extraction. Previous policy creation/quote spread/RBAC probes remain historical partial evidence. |
| 6 — MISA/VAT/artifacts/isolation | FAIL for financial export; isolation PASS | MISA batch `exp_6db5b9df0ae3` created 201 for reviewed XML1. Download 302, `Cache-Control: no-store`, Supabase GET 200 (6,013 bytes). Workbook has 13 columns but **wrong financial values** detailed below; artifact must not be used for import. VAT export immediately afterward returns 400 `UNAPPROVED_DOCUMENTS_IN_TX` because the first export changed status to exported. Outsider demo chief logs in 200 but receives 403 for this actual export download, uploaded image file and XML extraction; admin session restored. |

### XML completion evidence

| Invoice | Document | Job | Observed extraction |
| --- | --- | --- | --- |
| `0000101` | `doc_efab23295974` | `job_eea7db002e8b` | done at `00:41:20Z`; net 3,000,000, VAT 300,000, total 3,300,000; version 1; reviewed then exported by admin |
| `0000102` | `doc_2126f132ed45` | `job_9b7c73554c5c` | done at `00:42:09Z`; net 10,000,000, VAT 1,000,000, total 11,000,000; needs_review |
| `0000103` | `doc_5a7004c0f161` | `job_e9da40bcc59c` | done at `00:42:12Z`; net 8,000,000, VAT 800,000, total 8,800,000; needs_review |

These states demonstrate successful round-trip result persistence through the deployed callback flow; direct server-to-server HTTP 202 packets and HF runtime logs were not captured. Enqueue HTTP 200 alone is not used as that proof.

### Image jobs — all terminal; do not automatically restart

| File | Document | Job | Completed UTC / result |
| --- | --- | --- | --- |
| `01_hd_gtgt_vpp_sai_gon_3_3tr.jpg` | `doc_a197e03d8955` | `job_9203ba8de59b` | `00:44:24`, GPU task aborted |
| `02_hd_gtgt_alpha_may_in_10_4tr.jpg` | `doc_198f9a02c70f` | `job_810b82dda403` | `00:46:54`, GPU task aborted |
| `03_hd_gtgt_dao_tao_kct_8_5tr.jpg` | `doc_1ed7c46a0acb` | `job_a575d7433d32` | `00:49:24`, GPU task aborted |
| `05_hd_gtgt_tiep_khach_18tr.jpg` | `doc_e529ec4a8606` | `job_860816fb2eee` | `00:51:04`, GPU task aborted |
| `06_hd_gtgt_cloud_nhau_bong_do_6_6tr.jpg` | `doc_ce987bff240f` | `job_d4ecb647ddf1` | `00:53:25`, GPU task aborted |

Final poll at `00:56:36.425Z` confirms all five failed. HF log excerpt was requested, with signed URLs/secrets removed, to distinguish allocation timeout/quota/model failure; no specific cause is established by the generic error. No failed job was restarted merely because an observation timed out.

Follow-up read-only HF deployment discovery: public Space metadata identifies revision `31c3c901d3e1a45ead54f849a7242ffa03f82066`, runtime `RUNNING`, hardware `zero-a10g`, pySpaces `0.52.1`; README metadata selects `deploy/hf_space_app.py`. Inventory contains 270 repository files and **no `models/` paths or `.safetensors`/`.pth`/`.gguf` artifacts**. Thus the two intended packaged checkpoints are absent from the Space repository; availability through an external cache/mount or another configured path is not established. The published entrypoint wraps image inference in `@spaces.GPU(duration=60)`; both deployed orchestrator and inner Flask pipeline acquire `inference_lock` (an RLock). This is diagnostic context, not proof of timeout/deadlock. Runtime-log API access returned 401, so startup/model-loading and the actual GPU abort traceback remain unavailable without operator access. Do not raise duration, remove locks, upload unverified local checkpoints or claim a root cause based on this evidence alone.

### Defects measured on live and concrete local patch

1. **P0 — wrong MISA money/quantity and missing line VAT.** Workbook SHA-256 `47b1a3a994438e20a3c84990296c33b9b6a7984487a6395a4b876c1cc2b5aff8`, sheet `MISA_SME_2024`: H2=50 instead of 5; I2=4,000,000 instead of 400,000; J2=20,000,000 instead of 2,000,000; J4=30,000,000 instead of 3,000,000; L2:L4 all 0 instead of 200,000 / 100,000 / 300,000. Exporter's line-number parser stripped decimal separators from already numeric float values. Separately, XML line VAT was dropped in stateless mapping and DB insertion; live extraction line rows contained null rate/zero VAT despite source XML tax. **Local patch:** use shared numeric sanitizer, preserve typed Decimal without reinterpreting scale, preserve line tax through extraction/persistence, and regression-check the workbook's actual amounts, not only column count. Existing live data/artifact is not repaired by this local patch.
2. **P1 — reconciliation SQL not PostgreSQL portable.** `src/reconcile/bank_matcher.py` used `id IS NOT ?` in reservation release. Live error: `syntax error at or near "$2"`, `WHERE workspace_id = $1 AND id IS NOT $2 ...`. **Local patch:** portable `<>` only when there is a replacement transaction, with explicit no-replacement branch; tests cover switch/retain/release and foreign workspace preservation.
3. **P1 — second export contradicts precheck.** Precheck permits exported documents, but transaction guard only accepted approved. **Local patch:** accept approved/exported consistently; still reject needs_review even with force; keep document status update workspace-scoped. Test performs MISA then VAT, withdraws approval and verifies no third batch.
4. **P2 — bank reference header not recognized.** Golden CSV's `Số tham chiếu` omitted from auto-mapping. **Local patch:** recognize that header; regression parses the actual fixture and checks all three references/amounts/source rows. Previously imported live transactions remain unchanged; no duplicate re-import was performed.

Additional unpatched observation: XML header payment_method and vat_rate remain blank in the deployed extraction, while source XML carries payment information and line tax. The patch above preserves line VAT; it does not claim a completed repair of header payment parsing, KCT/mixed-rate representation or existing extraction revisions.

### Local files prepared for review (not pushed)

- `src/reconcile/bank_matcher.py`
- `src/pipeline/orchestrator.py`
- `src/services/export_service.py`
- `src/services/misa_exporter.py`
- `src/services/vat_report_exporter.py`
- `tests/test_bank_parser_vn.py`
- `tests/test_golden_flow_eval_and_gate.py`
- `tests/test_v3_postgres_compat.py`
- `tests/test_v3_remote_worker.py`

No Rule Pack, Workslop Guard, migrations, dependencies or model weights changed. This report is a tenth, untracked file. Screenshots, browser logs and `.agents/skills/` remain outside the proposed change set.

### Verification after the final source edit

Python 3.10.11; OMP/MKL/OPENBLAS/NUMEXPR=2. Cloud configuration removed from test subprocess environment; SQLite and storage redirected to temporary paths before app import. Three real-DB metadata/hash tests deselected; sliding-window local-checkpoint file excluded. Short pytest directory `.audit_live_backend` removed after completion.

| Command/gate | Exit / measured result |
| --- | --- |
| App import | 0, App integrity verified |
| Golden XML evaluator | 0, n=10, all_passed=true |
| Golden isolated E2E | 0, 4/4 checks, 13 columns, all_passed=true |
| Synthetic digital-PDF evaluator | 0, n=30, exact-match 0.9667, false-green 0, all_passed=true; not real scan OCR |
| Full pytest with stated exclusions | 0, **281 passed, 3 deselected**, one dependency deprecation warning, 58.66s |
| Node navigation/direct-upload tests | 0, **23 passed, 0 failed/skipped** |
| git diff --check | 0; Git also warns about future LF-to-CRLF conversion for test_bank_parser_vn.py, not whitespace errors |

The targeted suite also passed 25 tests. PG query translation/mock and isolated SQLite regressions do not replace live PostgreSQL retesting after deployment.

### Resume requirements

Approval is needed before committing/pushing the concrete local fix set, because the earlier approval covered only the original four-file deployment fix. After approval/deploy, rerun reconciliation and financial export against live. The stateless XML producer and Web App both use `orchestrator.py`; HF Worker must receive the relevant source update too before re-extraction can restore line VAT. Updating Vercel alone does not repair the old Worker payload or retained extraction. Diagnose image GPU failures from HF runtime logs before a single controlled retry. Do not mark full live acceptance, use the erroneous MISA artifact for real accounting, or bypass review/export checks.

## Current attempt — confirmed Worker URL, 2026-12-08 07:31–07:34 Bangkok

**Verdict: NO-GO for full Gate 3–6 acceptance.** The prior unknown-URL blocker is resolved by the operator's confirmation: Vercel Production uses `https://phatphan2005-vnextract-worker.hf.space`. The old non-worker hostname below is historical and is not the configured target. No secret values were requested, inspected or changed; no source code was changed, committed or pushed.

| Check | Measured result |
| --- | --- |
| Configured Worker health | At `2026-12-08T00:31:15.302Z`, HTTP 200, `{"status":"ok","worker_configured":true,"device":"cuda"}`. This proves public health reachability and a nonempty worker secret, not matching shared secrets or successful inference. |
| One XML retry | Application POST `documents/batch-extract` for `doc_efab23295974` returned 200 with one new job, `job_422d16e00bd9`. Poll returned HTTP 200, terminal `failed`, stage `dispatch_failed`, `attempts=0`, error `AI Worker từ chối job (HTTP 401).`, completed at `2026-12-08T00:31:26Z`. No accepted extraction or callback was observed. An enqueue response is not a successful Worker 202. |
| Worker auth negative probes | Direct POST with no signature returned 401 `INVALID_SIGNATURE/MISSING_SIGNATURE_HEADERS`; dummy invalid signature with current timestamp returned 401 `INVALID_SIGNATURE/SIGNATURE_MISMATCH`. Worker Date headers were within about 2 seconds of probe time. These are deliberate rejection tests, not the actual Vercel job's reason. |
| Bank import independent of Worker | Imported the existing `04_sao_ke_ngan_hang_mau.csv` once via the authenticated application, HTTP 201; document `doc_57b417f76cb2`, `transactions_imported=3`. GET bank-transactions 200 confirms 11,000,000 / 4,500,000 / 55,000 VND on November 12 / 14 / 18. All unreconciled; source rows 2–4 retained. |
| Bank parser fidelity observation | Auto-detection reported `bank_template=bidv`, but all `reference_no` fields are empty despite nonempty source CSV references (`FT2631600102`, etc.). Dates, amounts and descriptions survived. Reference preservation is not accepted; no duplicate re-import was attempted to mask this observation. |
| Dashboard and reconciliation | Metrics 200: total documents 4, failed invoices 3, approved/exported 0, spend 0. Reconcile list 200, count 0 because there are no extracted invoices. Zero totals are not proof of approved-spending correctness. |

**Gate disposition:** Gate 3 FAIL (Worker authentication; bank import only partially verified), Gate 4 BLOCKED (five-image extraction not dispatched until the single XML succeeds), Gate 5 PARTIAL (previous independent policy/quote/RBAC/negative controls retained; extraction-dependent actions unproven), Gate 6 PARTIAL (previous signed-file and isolation/blocked-export checks retained; successful MISA/VAT export unproven).

The client currently reduces Worker HTTP errors to a status-only message (`src/jobs/remote_worker.py`); the actual Vercel job's `INVALID_SIGNATURE` reason is therefore not present in the persisted error. Public health alone cannot establish secret equality. Requested the operator to verify/synchronize `AI_WORKER_SECRET` on Vercel Production and HF Worker, redeploy/restart, or supply only the non-secret rejection reason from HF logs for this job. No claim of a proven secret mismatch is made. Do not paste the secret into chat or disable HMAC to proceed.

Retained workspace and invited test accounts remain unchanged. Latest source HEAD is still `bc3479a1`; the report remains local/untracked. No real `data/app.db` access or direct PostgreSQL writes were performed by this audit. This section supersedes the older endpoint/timeout blocker below, while preserving its evidence.

## Latest recheck — 2026-12-08, approximately 07:06–07:12 Bangkok

**Verdict: NO-GO for complete live acceptance; worker dispatch is unresolved.** This section supersedes the configuration blocker in the previous attempt. Main remains `bc3479a1`; no further source changes, commits, pushes, cloud configuration changes or direct database access were performed. Workspace **Live Acceptance 2026-12-07** (`ws_9b3b816227`) and its invited chief/accountant accounts are retained.

| Gate | Result | Measured live evidence |
| --- | --- | --- |
| 0 — UI/deployment | Previous served-UI PASS; transient failure noted | Previously verified successful Vercel, Pages and CI deployment evidence for `bc3479a1` remains below. An initial `/login` navigation returned 500, request ID `0696f431`; subsequent cache-bypassed GET returned 200. Root cause of the transient failure is not established. |
| 1 — Health/storage/guard | PASS for Web App configuration; not worker liveness | At `2026-12-08T00:06:35.893691Z`, health 200, `status=healthy`, PostgreSQL 37 tables, `serverless=true`, `storage_backend=supabase`, `remote_worker_enabled=true`. Upload-config 200, `mode=direct_signed`. Authenticated legacy extract POST returns 503 `LOCAL_AI_UNAVAILABLE` (request `dd673fd2`). The health metadata reports configured worker mode, not a successful worker connection. |
| 2 — Workspace/RBAC | PASS for setup and previously tested role denials | Both invited accounts and assigned chief/accountant roles were verified in the preceding attempt. Current admin session works; original demo chief login also returns 200 and remains outside this isolated workspace. No replacement accounts were created in this recheck. |
| 3 — XML/bank Golden Flow | FAIL at remote dispatch | Three XMLs uploaded through Explorer using signed Storage flow. Observed upload-url 200, direct Supabase PUT 200, upload-complete 200. All three documents now exist in PostgreSQL but have `status=failed` and no extraction. First job polling returns 200, `status=failed`, `stage=dispatch_failed`, `attempts=0`, error `The read operation timed out`. No successful worker acceptance, callback, field extraction or bank reconciliation is claimed. |
| 4 — Five image extraction | BLOCKED | No five-image batch was dispatched while the XML worker path was failing. Synthetic-image source manifest remains verified locally. Signed original-file download independently works: application returns 302 to Supabase, followed by 200, 1,755 bytes with XML content. This proves retrieval, not image OCR or callback success. |
| 5 — P1/P2 modules | PARTIAL; complete gate blocked | Prior policy creation/quote comparison/RBAC smoke results remain below. Current December checklist 200 reports exactly 3 `UNAPPROVED_DOCUMENT` blockers, `can_close=false`. Close POST returns 400 `PERIOD_BLOCKED`, request `16f3574b`; no approval, successful close/reopen, document-grounded RAG or approved spending assertion is claimed. |
| 6 — Export/isolation | PARTIAL; successful export blocked | Admin export POST for all 3 failed XMLs returns 400 `PRECHECK_FAILED`; list exports returns 200 with count 0. Original demo chief, authenticated but outside this workspace, receives 403 for the actual document file (request `a86d8a14`), document audit and export list. No MISA/VAT artifact was generated or its columns inspected live. |

### Retained XML evidence

| Filename | Document ID | Final observed state |
| --- | --- | --- |
| `01_hd_gtgt_hop_le_duoi_5tr.xml` | `doc_efab23295974` | failed; job `job_d16e4889b8cf`, dispatch timeout |
| `02_hd_gtgt_tren_5tr_khop_sao_ke.xml` | `doc_2126f132ed45` | failed; extraction absent |
| `03_hd_gtgt_tren_5tr_tien_mat_canh_bao.xml` | `doc_5a7004c0f161` | failed; extraction absent |

### Concrete remaining dependency

The previously referenced public host `https://phatphan2005-vnextract.hf.space/api/v1/worker/health` returned HTTP 404 with an HF HTML page; the public HF metadata request for `phatphan2005/VNExtract` returned 401. These responses do not establish whether the Space is missing, private, renamed or otherwise inaccessible, and **do not prove that this is the current Vercel `AI_WORKER_URL`**. The actual configured worker URL has not been exposed by the runtime. Asked the operator for that non-secret public URL only; no HMAC secret was requested or changed.

Follow-up discovery: no Vercel/HF management connector is available in this tool session. Installed Vercel CLI reports `No existing credentials found`; the attempted read-only identity check did not establish an authenticated session and terminated with exit 1. No login was completed and no configuration was pulled. This checkout has only the GitHub origin remote and no `hf-space` ref; deployment documentation uses a placeholder worker host. Re-polling the same XML job still returns HTTP 200 with terminal `failed/dispatch_failed` and the same timeout. There is no verified running worker job to wait on or retry automatically.

Final blocker revalidation: at `2026-12-08T00:12:41.258Z`, the same job remained `failed/dispatch_failed` with `The read operation timed out` (poll HTTP 200); at `00:12:46.046Z`, the historical HF worker health URL still returned 404 HTML. After three consecutive goal turns encountering this same dependency and exhausting available read-only discovery, live acceptance is blocked pending the actual configured worker URL or authenticated operator access. This is not a completed acceptance or a running-process wait.

Resume by checking the configured worker's health endpoint, deployment/startup logs and reachability from Vercel. Once it returns 200, retry one XML through the authorized application workflow and require a real accepted job plus completed callback before submitting the remaining XML/image batch. Do not extend timeouts blindly, manually inject extraction results, or treat `remote_worker_enabled=true` as worker acceptance. Do not publish signed upload/download URLs or generated test passwords.

The recorded console 400/403/503 responses in this recheck correspond to deliberate negative probes. The transient login 500 is recorded separately. No real `data/app.db` was read or written. Full Gates 3–6 remain incomplete; README/PLAN have not been promoted to `live accepted`.

## Latest attempt — bc3479a1 (2026-12-07, approximately 23:25–23:36 Bangkok)

**Current verdict: NO-GO.** The historical attempt below is retained for traceability and is superseded by this section.

- User explicitly approved committing/pushing only four source files. Commit `bc3479a1fbd4e06400f185253f7e6f37691f62b1` contains exactly `docs/index.html`, `scripts/healthcheck.py`, `scripts/seed_demo.py`, `tests/test_persistent_data_paths.py`; push to origin/main succeeded. Screenshots, browser logs and this report were not committed.
- Vercel commit status `success`: deployment `Azd7ZDZD6uexL66DRyctdafskAdu`.
- GitHub Pages deployment `8353924823` has exact SHA `bc3479a1...`, environment `github-pages`, final status `success` at `2026-12-07T16:26:24Z`. Served HTML now contains the committed inline favicon.
- GitHub CI run `47866246935` (`VNExtract CI Quality Gate`, run 6) completed with `success`.
- User repaired original demo accounts externally. Admin/chief/accountant subsequently authenticated successfully (HTTP 200).
- Retained workspace: **Live Acceptance 2026-12-07**, ID **ws_9b3b816227**, URL https://vn-invoice-extractor.vercel.app/workspaces/ws_9b3b816227/explorer.
- With explicit user approval, registered `chief.live@vnextract.vn` (`usr_46474f6c84`) and `accountant.live@vnextract.vn` (`usr_3c660139c8`) through the workspace invite code (201 each). Admin assigned chief/accountant memberships (200 each). Generated passwords are not recorded in this report or repository.

| Gate | Current result | Live evidence |
| --- | --- | --- |
| 0 — UI/build/links | PASS for served UI; production alias SHA mapping remains indirect | Pages deployment matches commit, inline favicon served; Be Vietnam Pro and Vercel login links confirmed. Vercel has successful commit deployment status; no runtime commit endpoint independently identifies the production alias. |
| 1 — Three-tier health/guard/upload config | FAIL | At `2026-12-07T16:33:38Z`, health 200: PostgreSQL, 37 tables, serverless true, worker enabled true, **storage_backend local**. Authenticated legacy OCR endpoint returns 503 `LOCAL_AI_UNAVAILABLE`. Upload-config 200 still returns **multipart**, not direct_signed, including after the user reported a Production env redeploy. |
| 2 — Business/workspace/RBAC | PASS for account and membership setup | Workspace creation 201; original demo login 200; invited test accounts 201; role assignments 200. Accountant test account receives 403 for policy writes, review, exports and close-period requests. |
| 3 — XML and bank Golden Flow | FAIL | Uploaded the three specified XML files through Explorer. POST `/api/v1/workspaces/ws_9b3b816227/documents/upload` returned 500: `{"data":null,"error":{"code":"INTERNAL_ERROR","message":"[Errno 30] Read-only file system: '/var/task/data'"},"success":false}`. GET documents subsequently 200 with zero items. XML field/review/bank-match assertions cannot proceed. |
| 4 — Five JPGs / signed upload / worker callback | BLOCKED | Storage remains multipart and previous upload failed before creating documents. No claim of direct PUT, worker 202, job completion, signed preview or OCR correctness. All five source images exist locally; they are explicitly synthetic per manifest. |
| 5 — P1–P2.3 | BLOCKED for complete gate; partial API checks passed | Chief created LIVE_MEALS_CAP (10,000,000 VND, warn, statutory_override_allowed=false), HTTP 201; created two LIVE_HP_PRO quotes at 10M and 12.5M, HTTP 201 each; compare 200 with spread_pct=25. No invoice comparison yet. Empty-workspace checklist and dashboard metrics return 200. Off-topic RAG returns 200, abstained=true, reason INSUFFICIENT_SOURCE_EVIDENCE, citations=[], evidence_verified=false. Approved-spend filtering, invoice policy violations, CoA acceptance, document-grounded RAG and full period workflow remain unproven without uploads. |
| 6 — Exports/tenant isolation | BLOCKED for complete gate; isolation checks passed | Original chief/accountant (not members of the test workspace) receive 403 for documents, exports and RAG. Empty-workspace export precheck 200 can_export=false. Actual document/file isolation, 13-column MISA/VAT download and signed exports remain untested because no invoices could be uploaded. |

### Current configuration blocker and next action

UI smoke checks with the invited chief session also returned HTTP 200 for the workspace dashboard, reconcile, RAG and exports pages. DOM assertions found `#p2-governance-grid` on dashboard and `#panel-quotes` on reconcile. These verify rendered module availability only; document-dependent actions remain blocked. Current exports-page console check returned zero errors; the recorded 403 API requests are deliberate RBAC probes, not unexplained UI failures.

The observed multipart upload path tries local `/var/task/data` on Vercel's read-only filesystem. The actual runtime is not enabling Supabase Storage. In this source revision, activation requires `SUPABASE_URL` starting with `https://` or `http://` and a nonempty `SUPABASE_SERVICE_ROLE_KEY`. This audit did not inspect or change secret values. The user reported checking env/redeploying, but repeated cache-bypassed runtime checks still return local/multipart. Verify the correct Vercel project, Production scope, full Supabase project URL, nonempty service-role key, deployment completion and production alias; do not paste the key into chat.

Resume from upload-config when it returns direct_signed, then repeat XML and image uploads. Preserve the test workspace and test accounts. Do not substitute empty-workspace API success for end-to-end acceptance. No additional local code changes or pushes were made after the approved four-file commit.

## Historical pre-push attempt

## Outcome: NO-GO (live acceptance incomplete)

Test date: 2026-12-07, Asia/Bangkok (approximately 23:01–23:10).
Local main HEAD verified: `2a3c531670f090afe9012c5b729a0bf584b5681e`.
GitHub reports a successful Vercel status for this exact commit, targeting deployment `BNQd18fspo2GrMmDNsDAKtrDx22f`. This proves a successful deployment status attached to the commit, but the production domain alias was not independently matched to that deployment. Visual agreement alone does not establish alias identity.

URLs: https://vn-invoice-extractor.vercel.app/login and https://philipsgn.github.io/vn-invoice-extractor/.

## Gate evidence

| Gate | Status | Observed evidence / missing proof |
| --- | --- | --- |
| 0 — Build/UI/links | FAIL | Pages and login use Be Vietnam Pro. Login computed background `rgb(247,246,242)` matches `#F7F6F2`. All three Pages platform links lead to Vercel `/login`; login links back to Pages. Pages requests `/favicon.ico` at the domain root and receives 404. No other login console errors before authentication. Commit has a successful Vercel deployment status; production alias identity remains unverified. |
| 1 — Three-tier health | FAIL | `GET /api/v1/health` HTTP 200, status `healthy`, database backend `postgresql`, tables 37, serverless true, remote worker true, but storage reported `local`. Local inspection reveals a faulty helper import that forces this report; actual Storage configuration remains unverified. Authenticated OCR guard and upload-config cannot be tested without login. |
| 2 — Business/workspace/RBAC | FAIL | UI Business login for admin, then explicit Business API login for chief/accountant all return HTTP 401. Body: `{"error":"AUTH_FAILED","message":"Email hoặc mật khẩu không chính xác."}`. No workspace was created. |
| 3 — XML/bank reconciliation | BLOCKED | Requires authenticated test workspace. No live upload, review, reconciliation or audit assertions performed. |
| 4 — Images/Storage/worker/callback | BLOCKED | Requires authenticated test workspace and signed upload. Worker dispatch/callback and extraction accuracy remain untested live. |
| 5 — P1–P2.3 live modules | BLOCKED | CoA, expense policy, quotes, period close, spending and RAG not exercised live. |
| 6 — Export/tenant isolation | BLOCKED | No authenticated test workspace; no live export or cross-tenant assertions performed. |

Screenshots captured before local fixes: repository-root `live-pages-gate0.png` and `live-login-gate0.png`. Browser snapshots/network records are under `.playwright-mcp/`.

Public health excerpt observed on 2026-12-07:

```json
{"status":"healthy","components":{"cloud_split":{"db_backend":"postgresql","remote_worker_enabled":true,"serverless":true,"storage_backend":"local"},"database":{"backend":"postgresql","status":"ok","tables":37}}}
```

## Credential investigation

The three supplied demo credentials match `scripts/seed_demo.py` exactly. `AuthService.authenticate` emits the observed generic message when the user is missing or inactive; an active account with an incorrect password uses a different message. This is evidence of the response branch, not direct inspection of the live users table. No production database or secret was read, and no cloud seeding/configuration was performed.

Read-only follow-up: no DATABASE_URL, SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY or AI_WORKER_URL is present in the process environment or the local `inference/web_app/.env`. Only presence flags were output; no secret values were printed. Therefore this environment has no configured direct database access for verifying demo user existence/active status. No additional password attempts were made.

All five JPG files listed in `data/samples/real-invoices/manifest.json` exist locally. The manifest explicitly labels them `ai_generated_realistic_synthetic`, not real customer invoices. This verifies test input availability only, not live upload or OCR quality.

## GitHub deployment and CI evidence

The GitHub connector returned the following current state for exact commit `2a3c531670f090afe9012c5b729a0bf584b5681e`:

- Vercel status: `success`, deployment URL: https://vercel.com/tanphat260705-3771s-projects/vn-invoice-extractor/BNQd18fspo2GrMmDNsDAKtrDx22f
- Push workflow `VNExtract CI Quality Gate`: run `47847823366`, run number `5`, status `completed`, conclusion `success` (https://github.com/philipsgn/vn-invoice-extractor/actions/runs/47847823366).

These results concern the committed baseline, not the unpushed local fixes. A successful CI run does not establish authenticated live acceptance.

`VNEXTRACT_AUTO_SEED` is opt-in. The live value was not inspected. An operator must verify whether the demo users exist and are active, and confirm that the intended Vercel deployment uses the intended PostgreSQL database. Do not enable auto-seed or invoke `seed_demo()` blindly: that routine deletes other workspaces, users and jobs. The narrower `ensure_demo_accounts()` repairs accounts without that cleanup, but still writes demo credentials and requires explicit operator authorization on live.

## Local fixes awaiting approval to push

1. `scripts/healthcheck.py`: import the actual `is_supabase_storage` helper under the existing local alias. Previously the missing symbol was swallowed and storage always reported local. Added configuration-detection regression test in `tests/test_persistent_data_paths.py`, using synthetic env values without network requests.
2. `docs/index.html`: inline SVG favicon to avoid the Pages root favicon 404.
3. `scripts/seed_demo.py`: replace SQLite-only `INSERT OR IGNORE` in the account/workspace repair path with portable `INSERT ... ON CONFLICT(id) DO NOTHING`. This removes an identified PostgreSQL syntax blocker; it has not been executed on PostgreSQL live.

No commits, pushes, deploys, cloud env/secret changes, live password resets, or modifications to the real `data/app.db` were performed. README/PLAN were not promoted to live accepted.

## Offline verification

Python 3.10.11 with OMP/MKL/OPENBLAS/NUMEXPR threads set to 2. All DB operations used temporary SQLite. Tests reading the real DB's metadata/hash were deselected; the untracked sliding-window checkpoint tests were excluded.

Final verification after the last source-code fix:

| Check | Result |
| --- | --- |
| App import on temporary DB | exit 0; `App integrity verified!` |
| Full pytest excluding sliding-window checkpoint and three real-DB metadata tests | exit 0; 274 passed, 3 deselected, 1 deprecation warning; 51.94 s |
| Node DOM/direct-upload tests | exit 0; 23 passed, 0 failed |
| `git diff --check` | exit 0 |

The original demo auto-seed/login integration test is included in this passing suite and checks successful authentication plus preservation of existing sample documents on SQLite. This is not proof of PostgreSQL live seeding. Three evaluators were also run earlier in this audit: XML n=10, Golden E2E 4/4, digital-PDF smoke n=30, all exit 0 / all_passed true. Those evaluator runs preceded the final seed SQL edit and are not presented as post-edit re-runs.

## Resume requirements

1. User approval before pushing the concrete local fixes, as required by the goal objective.
2. A working Business account, or explicitly authorized operator repair of the demo users in the correct live database. Credentials alone cannot be repaired from a public browser session.
3. Recheck deployment SHA, health/storage and Gate 0 after deployment, then create and retain `Live Acceptance 2026-12-07` and execute Gates 1–6. There is currently no such workspace created by this audit to preserve.

Only 7/7 passing live gates permit a GO. The current result is NO-GO, not live accepted.
