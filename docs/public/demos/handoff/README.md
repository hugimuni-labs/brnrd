# A question worth keeping

A browser client-brief handoff adapter, with **public scripted replay** without a key and **visitor-router mode** with a key. The installed resident does not run in the tab; export is a file, not delivery. No provider call or deployed acceptance pass has been performed by us.

## Run and modes

`node scripts/serve_handoff.mjs` serves the main site on port 8765, the read-only peer on 8766, and a canary router stub on 8767. All bind to 127.0.0.1. This server is test tooling, not a backend forwarding service or production host.

Open `http://127.0.0.1:8765/brnrd/demos/handoff/` for the public UI. No key means a scripted fixture: every reply is labelled, no model or peer is contacted, and any local save still requires confirmation. Replay works on an ordinary non-loopback HTTPS origin. It proves presentation, not agent inference or composition.

In AI model settings, paste a visitor key, inspect the router address, choose a model and max_tokens (128–4096, default 1024), then apply. The browser calls that router directly. Otari defaults to `https://api.otari.ai/api/v1`, or `https://eu.api.otari.ai/api/v1` for `otk_v1_eu_` keys, with `alibaba/qwen3.8-flash`. Provider usage may incur charges under the visitor's account. No shared key, backend route, OpenRouter default or publisher-funded inference exists.

Setup is stored only in this tab's sessionStorage, with no cookies or cross-port mirroring. Closing the tab forgets the key; paste it again to resume the saved real capsule. Applying a replacement key preserves real capsule state and its call ledger. Forget-key/replay explicitly clears the local run. Keys never come from the URL. Router URLs must be HTTPS, except explicit loopback HTTP for tests; userinfo/query/fragment and the caller origin are rejected. Router redirects are refused. Any script executing on the caller origin can read tab storage; this is not isolation from hostile first-party code.

The published manifest declares the real Otari base_url and byok_router with mock=false. Public replay never loads it. The effective caller manifest is mock=false in visitor-router mode, mock=true in the explicit local harness. Peers inherit the caller's router/model/key and cannot replace them. The peer link targets the read-only brnrd.dev path. A deployment has not occurred.

`?harness=1` is available only on loopback with the labelled test server. It runs the actual reference interpreter against the local SSE double and real second-origin peer. It is not the public replay or a model answer. checks.html uses this same explicit harness. The fixture run counts 8 inference-shaped requests (6 initial + 2 resumed). The public scripted replay uses zero. A real model must still prove its count; the shared eight-call cap stops a run that exceeds it. Calls survive reload. A save receipt's callsAtSave is 5 or 7, before the final acknowledgement. Limits remain 2 concurrent calls, 15 seconds per inference request, 4 model steps per invocation, plus reference composition limits.

## Pin and inspection

Reference commit: `c664b0f2a7b8bb9a7d2a82468dfe474c4725001a`; Profile 0.2 baseline: `e4a8727d5c6807233b8976f28494bbdac7bc1c6e`. [runtime-lock.json](runtime-lock.json) stores upstream hashes; [PATCHES.md](PATCHES.md) names changes. Apache 2.0 licence and upstream README are retained. The copied engine closure/support is about 251 KB; optional widget UI, OAuth and LangChain bundles are omitted. Three upstream files are modified: engine.js, remote.js and llm.js. Remaining 23 blobs match the pin.

Read for the original slice: licences/README, engine, runner, remote loader, kernel, generated graph/validation, HOCON parser, model/client, MCP client, action registry/transport, sandbox host/worker and turn-control. For this pass, read the complete credential settings logic/markup/provider definitions in ui.js, complete otari-connect.js and byok.js, provider documentation, manifest template and router selection. The OAuth flow uses origin-as-client-ID, PKCE verifier/state in session storage, issuer/state/expiry validation and a token exchange before saving its key. It is not implemented here.

Chosen implementation: a small first-party settings panel. Vendoring the full 103 KB widget UI and OAuth/profile dependencies adds unused UI. More materially, upstream byok.js mirrors keys to loopback cookies shared across ports. That conflicts with our two-origin credential test. Our own tab-only storage avoids that path. No OAuth Connect button is offered; paste a key obtained through the permitted registration/credit process. No site-owner registration is required by this panel.

Still not audited line by line: form-actions, discovered-actions, CRUSE normalization, execution-stream, provider-http-error, web-crypto, trusted-types and trace support internals. Optional UI beyond its credential settings, nsdeploy/neuro-san history and normative HOCON reference at a separately pinned revision remain unread. This is not a full security audit.

Reference graph validation is a small generated validator, not a comprehensive external JSON Schema validator. Our strict preflight adds duplicate/front/schema checks and executable-definition rejection. Resolved JSON is the supported serialization. Site actions use the strict bounded schema subset in actions.js. Private context forwarding and peer code/actions are disabled. The MCP client remains in the reference closure but is not exercised by this fixture.

## Acceptance and manual real-key pass

`cd src/frontend && node --test e2e/handoff.e2e.mjs` exercises the interruption flow, seven checks-page receipts, refusals, a canary visitor key against the third-origin local OpenAI-compatible stub, and off-loopback replay. The canary test asserts exactly: no key in trace (including span storage), saved capsule, Markdown export or any peer request; only router Authorization carries it. It also checks max_tokens on all eight requests, caller-router inheritance, no cookies and key deletion. The stub deliberately echoes the canary into content and save arguments; redaction occurs before trace and dispatch. HTTP/provider errors are sanitized too. No real secret is used.

CI includes this file through `.github/workflows/ci.yml`'s `node --test --test-concurrency=1 --test-shard=${{ matrix.shard }}/4 e2e/*.e2e.mjs`. It runs on one of the four board shards; no additional workflow is required.

Once a permitted real key exists, run this manual pass:

1. Serve the main and peer origins. Clear the local run. Select visitor-router mode, paste the key, check US/EU `/api/v1`, select `alibaba/qwen3.8-flash`, max_tokens=1024. Do not copy the key into a trace, screenshot or exported file. Confirm effective mock=false.
2. Start the fixed synthetic outcome. Inspect browser Network: model requests go only to the selected router, with max_tokens=1024 and Authorization; manifest/graph/links requests to the peer carry no key. Approve only the shown intended origin/purpose. Decline once in a separate run and verify no contact/save.
3. Confirm save only after inspecting the exact capsule and sourced brief coordinates. Target: 6 model calls through the first save acknowledgement. The model may choose a different sequence; record the actual count, and stop if the eight-call cap is reached. Never raise it silently.
4. Close/reopen. The unresolved question must survive. Re-enter the key if the tab forgot it; the outcome/question must remain. Answer synthetically, confirm resave, export and compare capsule/request ID. Target: 2 further calls, total 8. Search trace/span data, capsule and export for the key without publishing it; inspect peer request headers/body/URL for absence.
5. Clear and try `alibaba/qwen3-14b` and `alibaba/qwen3-30b-a3b` with max_tokens=1024, if permitted by credits, to verify the documented output-limit failure is avoided. Verify errors/quota failures stop visibly without false success. Check key deletion and replay labels afterward.
6. After separately authorized deployment, repeat signed out on HTTPS main + Pages, verify JSON MIME/CORS, current Chromium and another browser, Otari browser CORS, credits/cost/expiry and availability through judging. A visitor-owned key alone does not establish free unrestricted judge access.

No real key/provider call, account, deploy, organizer contact, employer/customer data or public conformance claim in this pass. Remaining work is real-provider evidence and judging-access resolution, cross-browser/deployed acceptance, provenance/assets/human video and submission. No backend forwarding route is planned.

## Origin boundary and serving contract

The interactive bundle belongs on `https://hugimuni-labs.github.io/brnrd/demos/handoff/`, not brnrd.dev. The read-only peer files belong at `https://brnrd.dev/demos/client-brief/`. Pages has no board session; storage is still shared with every other script on the Pages origin, so this is not an isolation boundary from other repositories hosted there.

The account host session cookie is HttpOnly, SameSite=Lax, Secure with HTTPS public_base_url, with default Path=/. HttpOnly prevents reading the token, but a same-origin script can fetch authenticated API responses and writes. Board drafts, snapshots, UI state and Cache Storage are accessible to same-origin code. The root service worker scope covers demo paths even though its current fetch handler only serves / and /_app/immutable/. Moving the runtime removes that shared account origin.

spa.py serves exactly four peer files on GET/HEAD under /demos/client-brief/: agent-manifest.json, client-brief.network.json and links.json as application/json, index.html as text/html. Responses fix Access-Control-Allow-Origin to https://hugimuni-labs.github.io, never credentials or Set-Cookie; cookies cannot change the body. Unknown paths (including real extra files and missing named artifacts) return 404, never the SPA shell. No other board/API path gains CORS. Backend acceptance exercises each file/method and these refusal paths through create_app. Live deployed headers remain unverified.

The root brnrd.dev service worker cannot control the Pages document: registration is origin-bound. In addition, the actual worker fetch handler responds only to its own origin's immutable assets and root navigation; even a brnrd.dev-controlled page fetching /demos/client-brief/ falls through to the network. The Pages fetch therefore receives the peer server response, not the board shell/cache. This conclusion comes from board/shell.ts registration and service-worker.ts fetch branches; no deployed browser inspection was performed.

Merging this draft enables publication: docs.yml deploys Pages on main docs changes, and the cloud deployment follows main. Keep merge with inbox and do not merge before the permitted real-key acceptance pass. A green build alone is not permission to publish the unverified real mode.

Profile 0.2 §4 permits static direct BYOK and requires missing credentials to stop model calls. The pinned template and all three agentified examples use base_url and byok_router https://api.otari.ai/api/v1 with mock=false. Public replay is page logic; it does not claim that a model ran or change that published inference declaration. The loopback harness alone replaces its effective manifest with mock=true.

§3.1 requires support for model streaming. The keyed client now uses a suffix buffer: complete key matches are redacted and any suffix that could begin a key is held until the next chunk. The visible top-agent stream and trace receive only safe text, including when a key spans SSE chunks. Tool arguments are accumulated and sanitized before dispatch, never streamed into the UI.

Connect with Otari remains a later design item: add the pinned PKCE/state/issuer/expiry flow, adapt its key-saving hook to our tab-only store instead of upstream profile/cookies, test cancellation/state mismatch/expiry/exchange failures/US-EU routing and address cleanup with a local OAuth stub, then verify HTTPS redirect and real consent separately. Do not copy upstream saveKey unchanged. This adds account navigation and key issuance, so it needs a separate grant and real-key acceptance; no owner app registration is required by the reference design.
