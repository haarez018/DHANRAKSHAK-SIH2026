# DHANRAKSHAK — Build Status

Running checkpoint of what's built against [SPEC.md](SPEC.md) §11 build order.
Last updated: 2026-08-24.

## Done

### §11.1 — Scaffold — DONE
- Folder tree per §4, `requirements.txt`, `.env.example`, `.gitignore`, `README.md`.
- `backend/config.py` (fail-fast on `LLM_BACKEND=claude` without key), `db.py`, `models.py` (§7 schemas), `main.py` with `GET /health`.
- Verified live: `/health` → `200 {"status":"ok"}`.
- Python 3.14 accepted (SPEC updated to "3.11+"); 3.11 venv fallback documented in README.

### Component 1 — Extraction (§6) — DONE
- `llm/base.py` (ExtractorInterface), `llm/ollama_extractor.py`, `llm/claude_extractor.py`, `llm/__init__.py` (factory). Backend swappable by `LLM_BACKEND`.
- `engine/extraction.py`: prompt + robust JSON parse + **deterministic honesty gate** — identifiers kept only if (1) literal substring of input AND (2) match UPI / +91-mobile / ≥9-digit shape. Label prefixes + trailing punctuation stripped first. §2.1 enforced in code, not just prompt.
- **Done-gate (llama3.1:8b, 10 hand-written fixtures): amount 9/10, type 10/10, ids 10/10.**
  - amount miss = case 7 ("30 hazaar" → model typed 300000; model math slip, surfaced not fixed — see deferred item b).
  - The gate visibly works: case 10's raw model output still emits the URL `pension-verify-gov.in`; verified record returns `[]`.
- **Offline tests: 30/30 pass** (`backend/tests/test_extraction.py`), hermetic (mocked LLM). Includes explicit +91-phone keep test so the shape gate can't regress and eat a valid phone.
- Ground truth: `backend/tests/fixtures/test_complaints.json` (10 complaints + expected).
- Dev grader (live backend, not CI): `grade_extraction.py` — `python grade_extraction.py --model llama3.1:8b`.

### Synthetic dataset generator (§9 / §11.3) — DONE
- `data/maharashtra_geo.json` (20 real MH areas), `data/fraud_patterns.json` (2–3 templates × 9 fraud types), `data/generate_synthetic.py`.
- Generates 200 complaints (seed 42, reproducible), timestamps within last 72h, every record `is_synthetic=True`.
- **3 chains of deliberately different character** so scoring must rank non-trivially:
  - A: large-but-stale — 26 complaints, digital_arrest, Andheri Mumbai, 46–71h ago.
  - B: small-but-hot — 9 complaints, fake_trading_app, Hinjewadi Pune, 0–6h ago.
  - C: medium-diffuse — 18 complaints, otp_scam, Thane, 2–70h ago.
- **Anti-cheat invariants verified in the data:**
  - Near-miss decoy pairs, both sides present, zero overlap: `quickwealth.pay@ybl`(5) vs `quickwealth.pays@ybl`(3); `9820011223`(3) vs `9820011232`(3). Linking must NOT merge these.
  - Same-area noise: 10 complaints inside chain geographies sharing no mule + different MO → proximity alone can't fake a chain (verified 0 mule overlap with chains).
  - 125 of 136 mules are singletons; 17 complaints name no identifier.
- Output: writes `data/synthetic_complaints.json` (default). `--insert` also writes to DB.

### Component 2 — Linking (§6 / §11.4) — DONE
- `engine/linking.py`: builds a networkx graph, connected components = chains (`ChainResult`, superset of §7 Chain). Chains sorted by size desc, then amount desc.
- **Design decision (flagged + approved): strong-link ONLY forms chains** — a shared mule identifier matched EXACTLY (no fuzzy, no substring). Weak links (same fraud_type + area + time, `WEAK_LINK_WINDOW=24h`) are computed as annotation via `compute_weak_links()` but NEVER merge components.
  - Why mandatory (verified against the data, not assumed): decoys are deliberately same-fraud_type + same-area as the real chains (`quickwealth.pays@ybl` = fake_trading_app/Hinjewadi like chain B; `9820011223`/`9820011232` = upi_fraud/Dadar). A weak chain-forming edge would collapse every decoy into a real chain and the precision test would pass while being silently wrong. Exact-mule-only is what keeps them apart.
- **Verified on real dataset:**
  - 3 named chains recovered pure (100% one tag): A=26 (digital_arrest/Andheri), C=18 (otp_scam/Thane), B=9 (fake_trading_app/Hinjewadi).
  - **Decoy separation:** both near-miss pairs land in 4 distinct chains — `quickwealth.pay@ybl`≠`quickwealth.pays@ybl`, `9820011223`≠`9820011232`. Not merged.
  - **Noise rejection:** all 10 same-area-noise complaints (ids 63–72) stayed unlinked despite sharing areas with A/B/C.
  - Plus 3 legitimate 2-member chains (`kyc.pay@okhdfcbank`, `cash@okhdfcbank`, `kychelp@okicici`) — complaints tagged "singleton" that genuinely share an exact mule. **KEPT VISIBLE by decision** (no display threshold): they prove linking catches small rings, not just headline clusters. Scoring (Component 3) will rank them low on activity naturally — prominence handled there, not by discarding signal.
- **Tests: 13 linking tests pass** (`backend/tests/test_linking.py`), incl. §6 seeded 14-complaint/2-UPI → exactly 2 chains, bridging merge, both decoy-separation cases, noise rejection, roll-up correctness, weak-links-never-chain. **Full backend: 43/43** (30 extraction + 13 linking), hermetic.

### Component 3 — Scoring / clustering (§6 / §11.5) — DONE
- `engine/scoring.py`: geocode → DBSCAN → transparent activity_score. Scoring params live in `config.py` (weights validated to sum to 1.0 at load, else startup fails).
- **DBSCAN:** `eps=3km`, `min_samples=3`, haversine metric. Andheri↔Dadar (~11km) stay distinct (key requirement held). Tunable via `DBSCAN_EPS_KM` / `DBSCAN_MIN_SAMPLES`.
- **activity_score = 0.40*recency + 0.25*size + 0.35*linkage** (weights in config, sum enforced =1):
  - recency = `0.5 ** (hours_since_latest / 24)` — exp decay, 24h half-life.
  - size = `log(1+n) / log(1+max_n)` — log-scaled, max-normalized.
  - linkage = fraction of the cluster's complaints in a real ≥2 mule-chain (Component 2), **measured WITHIN the geographic cluster** — dense unlinked noise → low linkage → low score.
  - Weight order encodes the "intercept before cash-out" thesis: recency (actionable-now) leads, linkage (organized-vs-noise) second, size lowest.
- Every cluster's `score_breakdown` carries each component as `{raw, weight, weighted}` + formula string → "why flagged" is showable numbers, not a black box.
- **Counterfactual verified (the proof the map isn't lying):** drop linkage and a pure-noise cluster (Nerul, 13 recent complaints, 0 shared mules) scores 0.856 — indistinguishable from real chains (0.90–0.98). WITH linkage it drops to 0.570, a 0.22 gap below the lowest real chain. Frozen into the suite as `test_noise_cluster_scores_lower_on_linkage_than_real_chain` (matched size+recency, linkage the only variable).
- **Unresolvable locations excluded, never defaulted** to a city centre (no phantom clusters); returned in `unlocated_ids`.
- **cluster_id → chain_ids contract (for the frontend, confirmed):** each RiskCluster carries `chain_ids`; the frontend resolves those against the chains list to render distinct rings. Verified on the Dadar decoy hotspot (cluster #4): `chain_ids=[4, 6]` → chain 4 (mule `9820011232`, members 57–59) and chain 6 (mule `9820011223`, members 60–62) are TWO separate rings + 2 co-located singletons (76, 85). Linking's separation survives all the way to the map — a click shows two 3-complaint rings, not one blob.
- **Tests: 12 scoring tests pass** (`backend/tests/test_scoring.py`). **Full backend: 55/55** (30 extraction + 13 linking + 12 scoring), ~3s.
- **Surfaced tradeoffs (not bugs):** (1) DBSCAN density-chaining jitter-merges genuinely-adjacent localities (Hinjewadi+Wakad, Cidco+Garkheda) and two ~5–6km neighbors (Kurla→Andheri, Vashi→Nerul) — `eps` tunable if stricter separation wanted, at the cost of fragmenting sparse areas. (2) The 24h recency half-life is a tunable modelling choice (`RECENCY_HALF_LIFE_HOURS`).

### Brief generator (§6/§11.6) + API (§8/§11.7) — DONE
- `engine/brief.py`: RiskCluster → markdown brief. Honesty (§2) enforced in wording — SYNTHETIC banner, "not a prediction / not an accuracy figure" disclaimer, score shown AS its formula with the three weighted terms, decision-support language only ("prioritise monitoring", "system takes no enforcement action"). **Multi-chain clusters name each chain as a SEPARATE ring** — verified on the two hardest cases:
  - Dadar (#4, chains [4,6]): rings `9820011232` and `9820011223` shown separately.
  - Hinjewadi (#3, chains [3,5,8,9]): the near-miss pair `quickwealth.pay@ybl` (ring #3, real chain B) and `quickwealth.pays@ybl` (ring #5, decoy) render as distinct labelled rings with different counts/amounts, IDs in backtick monospace. The one-char difference stays legible — honest rendering holds where a reader's eye is most likely to slide.
- `engine/flags.py`: `amount_narrative_mismatch` (§8). Computed at ingest + single-complaint store, rendered in brief "Data-quality notes" when present. **Dormant on synthetic data** (empty narrative_summary → no narrative number to disagree) — this is correct, not a gap. Real customer is LLM-extracted complaints; covered by 7 `test_flags.py` tests incl. case 7 (amount 300000 vs narrative "Rs 30,000"). Note: exercised for real when non-synthetic complaints run through extraction in the demo.
- `main.py`: all 7 routes (§8) — `POST /complaints`, `POST /complaints/bulk`, `POST /ingest/synthetic` (loads `data/synthetic_complaints.json`), `POST /analyze` (linking+scoring, caches result in-process), `GET /clusters`, `GET /clusters/{id}/brief`, `POST /reset`. `/analyze` returns clusters with `chain_ids` intact (Dadar contract) + chains + params + unlocated_ids.
- `models.py`: added `flags: list[str]` (JSON column) to ExtractedComplaint.
- **sklearn cold-import (~23s truly-cold) warmed at startup** in lifespan (tiny DBSCAN fit before serving) → measured `/analyze` = 0.03s over HTTP on 200 complaints. First-call latency is deterministic; frontend can still show a loading state.
- **Tests: 67/67 backend** (30 extraction + 13 linking + 12 scoring + 7 flags + 5 API). API tests drive real flow via TestClient on a throwaway DB; assert every cluster has chain_ids, the decoy cluster has two SEPARATE rings, and a dedicated brief-honesty test (disclaimer present; `predicts`/`guaranteed`/`% accurate`/`freeze`/`block the account` absent; decision-support framing present).
- Bug caught+fixed mid-build: `/ingest/synthetic` passed `incident_timestamp` as a string into a datetime column → parse via `_parse_ts` before insert.

### Frontend (§10/§11.8) — BUILT, pending final visual sign-off
- React+Vite+Leaflet+OSM (no paid keys). `MapView` (risk circles coloured by activity_score, cool→hot ramp, `invalidateSize` on mount+resize so the map never renders grey/half-drawn), `ComplaintInput` (Load synthetic / Reset / live extract), `ChainPanel` (**per-chain rendering from chain_ids, never collapsed** — verified on Hinjewadi's 4 rings incl. near-miss pair on separate cards + why-flagged bars), `BriefModal` (fetch + render markdown + Copy). Persistent SYNTHETIC badge. `api.js` → 7 routes via Vite proxy. Ops-room dark aesthetic, mono for data, reduced-motion + focus-visible.
- **BUG CAUGHT ON VISUAL INSPECTION + FIXED: `/ingest/synthetic` was additive** — running it twice (test click + demo click) stacked 200+200=400 rows, which doubled every cluster's size/recency density, inflating+flattening scores (Thane showed 0.96/n=54, Nerul-the-noise floated to 0.93) and collapsing the real-vs-noise gap that is the honest core of the system. Root cause was the data path, NOT scoring (engine untouched). Fix: ingest now clears existing synthetic rows before loading (idempotent) → clicking Load twice always yields exactly 200. Verified live: double-ingest → count 200, ranked list back to verified distribution (Thane 0.85/n27, Andheri 0.81, Hinjewadi 0.79/4rings, gap down to noise ~0.57, Nerul 0.57, cool-slate 0.25). Regression test `test_double_ingest_does_not_double_data` added. This class of bug (correct engine + correct UI, wrong wiring feeding doubled data) is only catchable by looking at the running whole — the reason the human-eyes step is not optional.
- **Tests: 68 backend** (was 67 + the double-ingest regression). Screenshots still pending (in-app Browser pane must be displayed to composite).

### Audit ledger (hash-chained tamper-evidence) — DONE
- `engine/ledger.py`: append-only hash chain. Block = `{index, timestamp, cluster_id, chain_ids, brief_hash (sha256 of brief), payload_summary, prev_hash, block_hash}`. Genesis at index 0 (prev_hash = 64 zeros). `block_hash = sha256(canonical(all fields))`. `verify_chain()` recomputes each block_hash (catches field mutation) AND checks prev_hash links + sequential index (catches reorder/delete) → returns `{valid, broken_index, reason}`, broken_index = first failure.
- **Naming honesty (§2):** called a "hash-chained tamper-evident audit ledger" / "permissioned single-authority append-only ledger using blockchain's integrity primitive" everywhere — explicitly NOT a distributed blockchain (no consensus/mining/network/token). The pitch answer: evidence-integrity / chain-of-custody for intelligence that becomes evidence.
- **Persistence:** SQLite table `audit_ledger` (chosen for consistency with existing storage + transactional append; tamper-evidence comes from the hash chain, not storage immutability). Model `AuditBlock` in models.py.
- **Issue semantics (flagged):** `GET /clusters/{id}/brief` = preview (no ledger entry). `POST /clusters/{id}/issue-brief` = formally ISSUE (generate brief + append block). Previewing ≠ issuing into the custody record.
- **Routes:** `POST /clusters/{id}/issue-brief`, `GET /ledger`, `GET /ledger/verify`, `POST /ledger/demo/simulate-tamper?index=N` (DEMO-ONLY, clearly marked — mutates a block's brief_hash to prove detection), `POST /ledger/reset`. `/reset` does NOT clear the ledger (audit trail persists a data reload); `/ledger/reset` is separate.
- **Live tamper demo verified:** issued 3 briefs (genesis→Thane→Hinjewadi→Dadar, each prev_hash = prior block_hash), verify=valid; tampered block 1 → verify=**invalid, broken_index=1, "block_hash mismatch — contents altered"**. The 20-second pitch moment works.
- **Tests: 9 ledger tests** incl. the load-bearing `test_tamper_detected_at_correct_index` (mutate block 1 → invalid at index 1), later-block tamper, reorder/delete detection, genesis + empty-ledger handling. **Full backend: 77/77.**
- Core engine (extraction/linking/scoring/brief) untouched — ledger is additive.

### Ledger frontend panel (restrained) — DONE
- Topbar "⛓ Ledger" button → `LedgerModal`: status banner (green "chain intact" / red "TAMPERING DETECTED at block #N"), compact block list (index, summary, prev→hash, rings), buttons: Verify integrity / Simulate tamper / Restore clean.
- `BriefModal` gained an "Issue + record" button (`POST /issue-brief`) so previewing a brief is distinct from formally issuing it to the ledger — the honest issue-vs-preview semantics made visible ("Preview — not yet recorded" → "Issued → recorded as ledger block #N").
- **Verified live in the running UI:** issued 2 briefs → open ledger → green "✓ Chain intact — 3 blocks" → click Simulate tamper → banner snaps **red** "✗ TAMPERING DETECTED — integrity broken at block #1", block #1 flagged "altered ✗" (red border), downstream #2 also red, genesis neutral → Restore clean → back to green. The intact→tamper→caught arc is on-screen. No console errors.
- **NOTE: git — restore-point commit `6a112ce` made (author: Mohammed Haarez, single-h email, NO Claude trailer, per instruction). The ledger-panel changes above are UNCOMMITTED** (working tree) pending a go-ahead for a second commit.

## Decisions locked
- **Ingest:** JSON-file is the default path; `/ingest/synthetic` (§8) will read `data/synthetic_complaints.json`. `--insert` stays the DB option. Keeps generation/ingestion decoupled + gives a stable inspectable artifact for demo reset.
- **LLM:** develop/demo on Ollama `llama3.1:8b` (pulled, verified). Claude path built + swappable but unused so far.

## Deferred (do NOT lose these)
- **(a) Template variety:** add 2–3 more templates per fraud type in `fraud_patterns.json`. Only matters if the raw dataset is screenshotted for the jury (mad-lib skeleton would show). Doesn't affect linking/scoring/extraction. Cheap; do later.
- **(b) `amount_narrative_mismatch` flag:** when building `/analyze` (§8), flag complaints where extracted `amount` disagrees with a numeric value in `narrative_summary` (do not overwrite — human decides). Case 7 is the first customer. Note already added to SPEC §8.

## Next up
**Frontend — §10 / build order §11.8.** React (Vite) + Leaflet + OpenStreetMap tiles (no paid keys). Components: `MapView` (risk clusters as circles sized/coloured by activity_score, deeper red = higher; click → ChainPanel), `ComplaintInput` (paste + submit; "Load synthetic demo data" button = `/ingest/synthetic` then `/analyze`; "Reset"), `ChainPanel` (selected cluster's linked complaints, shared mules, score breakdown as recency/size/linkage bars — **must render per-chain from `cluster.chain_ids`, never collapse into one label**; Dadar/Hinjewadi are the test), `BriefModal` ("Generate brief" → `/clusters/{id}/brief`, Copy button). Persistent "SYNTHETIC DEMO DATA" badge (§2). Backend base URL → the API above. `api.js` calls the 7 routes.

Backend is DONE end to end: honest extraction → precise linking → transparent scoring → readable brief, 67/67 tests, all served over the API. Everything left is rendering what the backend already proves.
