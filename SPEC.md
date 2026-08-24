# DHANRAKSHAK — Build Specification

This file is the single source of truth for building this project. **Claude Code: read this entire file before writing any code. Build in the order given in §11. Do not add features not listed here. Do not remove the honesty constraints in §2.**

---

## 1. What this is

DHANRAKSHAK ("protector of wealth") is a cybercrime complaint-intelligence engine for state cyber-cell officers.

It ingests cybercrime complaint text, extracts structured data from it, links related complaints into fraud chains (via shared mule identifiers / patterns), scores the resulting geographic clusters by how active they are right now, and presents officers a map-based dashboard with a one-click actionable brief per cluster.

**Built for:** SIH 2026, Problem Statement SIH26184, Ministry of Home Affairs.
**Pilot geography:** Maharashtra (highest cybercrime complaint volume and highest amount lost in India).

**One-line purpose:** turn a stream of isolated complaints into ranked, geographic, act-on-now intelligence — so money can be intercepted before cash-out instead of investigated after.

---

## 2. HONESTY CONSTRAINTS (hard requirements — never violate)

These are non-negotiable. They protect the project from collapsing under expert scrutiny. Claude Code must obey these in all generated code, comments, UI copy, logs, and docs:

1. **Never label the risk scoring as "prediction of the future" or claim forecasting accuracy.** The system does pattern-based risk scoring on real complaint inputs — it ranks which existing clusters are hot now based on recency, size, and linkage. It does NOT claim to know a future withdrawal location as ground truth.
2. **Never display a fabricated accuracy/precision metric.** If a metric is shown, it must be a transparent, self-defined score (e.g. `cluster activity score = f(recency, size, linkage density)`) with the formula visible, not a made-up "94% accurate."
3. **The demo dataset is synthetic and must be labelled as such** in the UI (a small persistent "SYNTHETIC DEMO DATA" badge) and in the data files. Synthetic data is patterned on publicly reported Maharashtra fraud trends — it is not real victim data.
4. **The system is a decision-support layer, not a banking/enforcement hook.** No code may claim to freeze accounts, call banks, or take real-world action. It generates intelligence briefs for humans to act on.
5. **Where a real-world integration (NCRP feed, bank API) would exist in production, represent it as a clearly-named stub/adapter** with a comment `# PRODUCTION INTEGRATION POINT — stubbed for demo`.

---

## 3. Tech stack (fixed versions where given)

- **Language:** Python 3.11+
- **Backend:** FastAPI + Uvicorn
- **LLM (entity extraction):** swappable via env var `LLM_BACKEND = ollama | claude`
  - `ollama`: local, model `llama3.1:8b` (or `mistral`) via the Ollama HTTP API at `http://localhost:11434`
  - `claude`: Anthropic API, model `claude-sonnet-4-6`, key from env `ANTHROPIC_API_KEY`
  - Both paths must implement the SAME interface (§6) so the rest of the system is backend-agnostic.
- **Graph/linking:** `networkx`
- **Clustering:** `scikit-learn` (DBSCAN)
- **Storage:** SQLite (file `data/dhanrakshak.db`), via SQLModel or plain `sqlite3`
- **Frontend:** React (Vite) + Leaflet.js + OpenStreetMap tiles (NO Google Maps, NO paid tile keys)
- **Charts (if any):** Recharts
- **Everything must run locally at zero cost.** No paid API is required on the critical path (Ollama path must fully work offline).

---

## 4. Folder structure (create exactly this)

```
dhanrakshak/
├── SPEC.md                       # this file
├── README.md                     # generated: how to run
├── .env.example                  # template env (see §5)
├── requirements.txt
├── backend/
│   ├── main.py                   # FastAPI app + routes (§8)
│   ├── config.py                 # loads env, exposes settings
│   ├── db.py                     # SQLite init + session
│   ├── models.py                 # data models / schemas (§7)
│   ├── llm/
│   │   ├── __init__.py
│   │   ├── base.py               # ExtractorInterface (§6)
│   │   ├── ollama_extractor.py
│   │   └── claude_extractor.py
│   ├── engine/
│   │   ├── extraction.py         # Component 1 (§6)
│   │   ├── linking.py            # Component 2 (§6)
│   │   ├── scoring.py            # Component 3 (§6)
│   │   └── brief.py              # generates the actionable brief text
│   └── tests/
│       ├── test_extraction.py
│       ├── test_linking.py
│       └── test_scoring.py
├── data/
│   ├── generate_synthetic.py     # Component: dataset generator (§9)
│   ├── maharashtra_geo.json      # city/area coords for MH (§9)
│   ├── fraud_patterns.json       # MO templates (§9)
│   └── dhanrakshak.db            # created at runtime
└── frontend/
    ├── index.html
    ├── package.json
    ├── vite.config.js
    └── src/
        ├── main.jsx
        ├── App.jsx
        ├── api.js                # calls backend
        └── components/
            ├── MapView.jsx       # Leaflet map + risk zones
            ├── ComplaintInput.jsx
            ├── ChainPanel.jsx    # linked-complaint detail
            └── BriefModal.jsx    # one-click brief output
```

---

## 5. Environment (`.env.example`)

```
LLM_BACKEND=ollama            # ollama | claude
OLLAMA_URL=http://localhost:11434
OLLAMA_MODEL=llama3.1:8b

ANTHROPIC_API_KEY=            # only needed if LLM_BACKEND=claude
ANTHROPIC_MODEL=claude-sonnet-4-6

DB_PATH=data/dhanrakshak.db
```

`config.py` loads these. If `LLM_BACKEND=claude` and no key present, **fail fast** with a clear error message.

---

## 6. Component specs (the engine)

Each component has a strict input/output contract. Build and test them in isolation before wiring together.

### Extractor interface (`llm/base.py`)

```python
class ExtractorInterface:
    def extract(self, complaint_text: str) -> ExtractedComplaint:
        """Takes raw messy complaint text, returns structured ExtractedComplaint (§7)."""
```

Both `ollama_extractor` and `claude_extractor` implement this. Selection is by `LLM_BACKEND`.

### Component 1 — Extraction (`engine/extraction.py`)

- **Input:** raw complaint text (messy, natural language, may be Hinglish).
- **Output:** `ExtractedComplaint` (§7).
- **Behaviour:** prompt the LLM to return STRICT JSON only (no prose). Parse robustly (strip code fences, handle partial). Fields it must try to extract: `amount`, `currency`, `fraud_type` (from a fixed enum §7), `mule_identifiers` (list of UPI IDs / account numbers / phone numbers found), `victim_location_text`, `incident_timestamp` (or null), `narrative_summary` (<=1 sentence).
- **Done when:** given 10 varied hand-written test complaints, it returns valid JSON with correct `amount` + at least one mule identifier + a plausible `fraud_type` for each. Test in `test_extraction.py` with a mocked LLM so it runs offline in CI.

### Component 2 — Linking (`engine/linking.py`)

- **Input:** the set of stored `ExtractedComplaint` records.
- **Output:** `Chain` objects (§7) — groups of complaints connected by shared mule identifiers or matching fraud MO.
- **Behaviour:** build a networkx graph; nodes = complaints, edges = shared identifier (strong) or same `fraud_type` + same area within a time window (weak). Connected components = chains. Each chain gets a `chain_id`, member complaint IDs, the shared identifiers, total amount, member count, earliest/latest timestamp.
- **Done when:** given a seeded set where 14 complaints share 2 UPI IDs, it produces exactly the expected chain grouping. Deterministic test in `test_linking.py`.

### Component 3 — Scoring & clustering (`engine/scoring.py`)

- **Input:** chains + their geolocated complaints.
- **Output:** `RiskCluster` objects (§7) — geographic clusters with an **activity score**.
- **Behaviour:**
  - Geocode complaints to coords using `maharashtra_geo.json` lookup (area/city → lat/lng). No external geocoding API.
  - DBSCAN on coords to form spatial clusters.
  - Compute a TRANSPARENT activity score per cluster:
    ```
    activity_score = w1*recency_factor + w2*normalized_size + w3*linkage_density
    ```
    where `recency_factor` decays with time since latest complaint, `size` = complaints in cluster, `linkage_density` = how interconnected the chains are. Weights `w1, w2, w3` defined in config, and the formula must be exposed in the API response so the UI can show "why flagged".
- **Done when:** clusters return with scores in `[0, 1]`, sorted desc, and each includes the component breakdown. Test in `test_scoring.py`.

### Brief generator (`engine/brief.py`)

- **Input:** a `RiskCluster`.
- **Output:** a formatted plain-text/markdown brief: cluster location, activity score + breakdown, member complaints, shared mule identifiers, total amount at risk, suggested action ("prioritise monitoring of the following withdrawal-point cluster..."). Honest framing per §2 — no claims of certainty.

---

## 7. Data schemas (`models.py`)

```python
FraudType = Enum(
    "digital_arrest", "upi_fraud", "investment_scam", "fake_trading_app",
    "loan_app", "otp_scam", "kyc_fraud", "job_scam", "other"
)

ExtractedComplaint:
    id: int
    raw_text: str
    amount: float | None
    currency: str = "INR"
    fraud_type: FraudType
    mule_identifiers: list[str]       # UPI IDs, acct nos, phones
    victim_location_text: str | None
    victim_lat: float | None          # filled by geocode step
    victim_lng: float | None
    incident_timestamp: datetime | None
    narrative_summary: str
    is_synthetic: bool = True         # §2 constraint

Chain:
    chain_id: int
    complaint_ids: list[int]
    shared_identifiers: list[str]
    total_amount: float
    member_count: int
    earliest: datetime
    latest: datetime

RiskCluster:
    cluster_id: int
    centroid_lat: float
    centroid_lng: float
    area_name: str
    complaint_ids: list[int]
    chain_ids: list[int]
    total_amount: float
    activity_score: float             # [0, 1]
    score_breakdown: dict             # {recency, size, linkage} — for "why flagged"
```

---

## 8. API (`backend/main.py`)

All JSON. CORS open for local dev.

- `POST /complaints` — body `{text: str}` → runs extraction, stores, returns `ExtractedComplaint`.
- `POST /complaints/bulk` — body `{texts: [str]}` or CSV upload → batch extract + store.
- `POST /ingest/synthetic` — loads the generated synthetic dataset into the DB (for demo reset).
- `POST /analyze` — runs linking + scoring over all stored complaints → returns `{clusters: [RiskCluster], chains: [Chain]}`. **Note (from Component 1 build):** where the extracted `amount` disagrees with a numeric value in `narrative_summary`, surface the conflict on the complaint (a `flags: ["amount_narrative_mismatch"]` field) — do not silently overwrite; a human decides.
- `GET /clusters` — returns current ranked clusters.
- `GET /clusters/{id}/brief` — returns the generated brief for a cluster.
- `POST /reset` — clears DB (demo convenience).

---

## 9. Synthetic dataset generator (`data/generate_synthetic.py`)

Generates realistic-but-fake Maharashtra complaints. Every record `is_synthetic=True`.

- **Geography:** use `maharashtra_geo.json` — real coordinates for Mumbai (and areas: Andheri, Dadar, Thane, Navi Mumbai), Pune (Hinjewadi, Kothrud), Nagpur, Nashik, Aurangabad. Provide ~20 area entries with lat/lng.
- **Fraud patterns:** `fraud_patterns.json` — MO templates per `FraudType` with natural-language complaint text templates reflecting real reported Maharashtra trends (digital arrest, fake trading/investment apps, UPI fraud, KYC). Templates have slots for amount, mule UPI ID, area, timestamp.
- **Mule reuse:** deliberately reuse a small pool of mule UPI IDs / phone numbers across multiple complaints so linking (Component 2) has real chains to find. E.g. 8 mule IDs shared across ~60 of 200 complaints, clustered in specific areas so scoring produces visible hotspots.
- **Volume:** generate ~200 complaints by default (configurable), with timestamps spread over the last 72h so recency scoring is meaningful.
- **Output:** writes complaints as JSON the `/ingest/synthetic` route can load, OR inserts directly into the DB.
- **Goal:** the generated set must produce, after `/analyze`, at least 3–4 clear geographic hotspot clusters of differing activity scores — so the demo map visibly lights up with differentiated red zones.

---

## 10. Frontend (demo centrepiece)

- **`MapView.jsx`:** Leaflet map, default view centred on Maharashtra. Renders risk clusters as circles sized/coloured by `activity_score` (deeper red = higher). Clicking a cluster opens `ChainPanel`.
- **`ComplaintInput.jsx`:** textarea to paste a complaint + submit; also a "Load synthetic demo data" button (calls `/ingest/synthetic` then `/analyze`) and a "Reset" button.
- **`ChainPanel.jsx`:** shows selected cluster's linked complaints, shared mule identifiers, total amount, and the score breakdown ("why flagged": recency/size/linkage bars).
- **`BriefModal.jsx`:** "Generate brief" button → shows the `/brief` output, with a Copy button.
- **Persistent "SYNTHETIC DEMO DATA" badge** in a corner (§2 constraint).
- Keep UI minimal: map + input panel + detail panel. No login, no settings, no multi-page routing.

---

## 11. Build order (follow this sequence)

1. **Scaffold** — folders, `requirements.txt`, `.env.example`, `config.py`, `db.py`, `models.py`. Get FastAPI running with a `/health` route.
2. **Component 1 (Extraction)** + both LLM backends behind the interface. Test offline with mocked LLM. Verify against 10 hand-written complaints.
3. **Synthetic dataset generator** — so downstream components have real data to work on. Verify it produces linkable chains and clusterable hotspots.
4. **Component 2 (Linking)** — deterministic test passes.
5. **Component 3 (Scoring)** — clusters with transparent scores.
6. **Brief generator.**
7. **Wire the API (§8) end-to-end:** ingest synthetic → analyze → clusters → brief.
8. **Frontend** — map, input, chain panel, brief modal. Connect to API.
9. **README** — exact run steps for both LLM backends.
10. **Demo hardening** — a `/reset` + reload path that works flawlessly live; seed data loads in <5s.

**Acceptance for "done":** from a clean checkout, a person can (a) start backend + Ollama, (b) start frontend, (c) click "Load synthetic demo data", (d) see the Maharashtra map light up with differentiated risk clusters, (e) click a cluster, see its linked complaints + why-flagged breakdown, (f) generate a brief and copy it — all offline, zero paid services, with the synthetic-data badge always visible.

---

## 12. Out of scope (do NOT build)

- No user authentication / roles / multi-tenant.
- No mobile app.
- No blockchain anything.
- No real bank/NCRP API calls (stubs only, per §2.5).
- No cloud deployment config beyond an optional single Render free-tier note in the README.
- No fabricated accuracy metrics or "prediction" claims anywhere.
