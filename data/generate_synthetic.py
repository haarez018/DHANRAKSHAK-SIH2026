"""Synthetic dataset generator (SPEC §9).

SYNTHETIC DEMO DATA — every record is is_synthetic=True (SPEC §2.3). Patterned on
publicly reported Maharashtra fraud trends; not real victim data.

Design intent (SPEC §9 + build-review constraints): this generator must NOT
flatter the pipeline. It deliberately produces:
  - 3 reused-mule CHAINS of different character (large-stale / small-hot /
    medium-diffuse) so scoring has to rank non-trivially;
  - SINGLETON mules that link to nothing;
  - NEAR-MISS decoy pairs (look similar, different fraudster) that linking must
    NOT merge;
  - UNRELATED same-area noise so geographic proximity alone can't fake a chain.

Usage (from repo root):
    python data/generate_synthetic.py                 # writes JSON
    python data/generate_synthetic.py --n 200 --seed 42
    python data/generate_synthetic.py --insert        # also insert into DB
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

DATA_DIR = Path(__file__).parent
GEO_PATH = DATA_DIR / "india_geo.json"
PATTERNS_PATH = DATA_DIR / "fraud_patterns.json"
OUT_PATH = DATA_DIR / "synthetic_complaints.json"


# --- amount formatting -------------------------------------------------------

_ONES = {
    500: "five hundred", 1000: "one thousand", 5000: "five thousand",
    10000: "ten thousand", 15000: "fifteen thousand", 20000: "twenty thousand",
    25000: "twenty five thousand", 30000: "thirty thousand",
    40000: "forty thousand", 50000: "fifty thousand",
}


def _group_indian(n: int) -> str:
    """1234567 -> '12,34,567' (Indian numbering)."""
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def format_amount(value: int, rng: random.Random) -> str:
    """Render a rupee integer in one of several messy real-world styles."""
    styles = []
    if value % 100000 == 0:
        styles.append(f"{value // 100000} lakh")
    if value % 50000 == 0 and value >= 150000:
        lakh = value // 100000
        rem = value % 100000
        if rem == 50000:
            styles.append(f"{lakh} lakh {rem // 1000} thousand")
    if value % 100000 != 0 and value >= 100000 and (value % 10000 == 0):
        styles.append(f"{value / 100000:g} lakh")
    styles.append(f"Rs {_group_indian(value)}")
    styles.append(f"rs.{_group_indian(value)}/-")
    styles.append(f"₹{_group_indian(value)}")
    styles.append(f"{_group_indian(value)} rupees")
    if value in _ONES:
        styles.append(_ONES[value])
    return rng.choice(styles)


# --- mule identifier generation ----------------------------------------------

_UPI_BANKS = ["okaxis", "ybl", "oksbi", "okhdfcbank", "okicici", "paytm", "apl"]


def _rand_upi(rng: random.Random) -> str:
    stem = rng.choice(
        ["collect", "pay", "verify", "refund", "support", "recovery", "help",
         "wallet", "cash", "prime", "kyc", "reward"]
    )
    suffix = rng.choice(["", str(rng.randint(1, 99)), ".fast", ".pay", "help"])
    return f"{stem}{suffix}@{rng.choice(_UPI_BANKS)}"


def _rand_phone(rng: random.Random) -> str:
    n = "".join(str(rng.randint(0, 9)) for _ in range(9))
    first = rng.choice("6789")
    num = first + n
    return ("+91" + num) if rng.random() < 0.4 else num


def _rand_account(rng: random.Random) -> str:
    return "".join(str(rng.randint(0, 9)) for _ in range(rng.choice([11, 12, 14])))


def _rand_mule(rng: random.Random) -> str:
    return rng.choices(
        [_rand_upi(rng), _rand_phone(rng), _rand_account(rng)],
        weights=[0.6, 0.3, 0.1],
    )[0]


def _unique_mule(rng: random.Random, used: set[str]) -> str:
    """A random mule GUARANTEED not to collide with any already-used identifier
    (chain mules, decoy ids, or previously-drawn singleton/noise mules).

    Without this, at scale two 'unrelated' complaints can randomly draw the same
    UPI handle and get linked into an unintended chain — which would silently
    break the anti-cheat guarantees (singletons must stay singletons, noise must
    not chain). Reserving used ids keeps precision honest as the dataset grows.
    """
    for _ in range(100):
        m = _rand_mule(rng)
        if m not in used:
            used.add(m)
            return m
    # Extremely unlikely fallback: force uniqueness with a suffix.
    m = f"{_rand_upi(rng)}.{len(used)}"
    used.add(m)
    return m


# --- structures --------------------------------------------------------------


@dataclass
class ClusterSpec:
    name: str
    character: str
    fraud_type: str
    area: str
    city: str
    mules: list[str]
    n: int
    # recency window in hours (min, max) before `now`
    recency_hours: tuple[float, float]
    # spatial jitter in degrees (how tight the cluster is)
    jitter: float
    # Cash-out hub: where this ring's mules WITHDRAW cash — deliberately a
    # DIFFERENT city from the victims. Models real mule behaviour (victimise
    # widely, cash out through a few concentrated hub cities) so the withdrawal
    # view tells a genuinely different story from the victim-activity view.
    cashout_area: str = ""
    cashout_city: str = ""
    # Characteristic hour-of-day band this ring tends to cash out in. A MODELLING
    # ASSUMPTION (rings operate on daily rhythms: post-banking-hours, pre-dawn
    # before monitoring, etc.), not observed withdrawal times — it feeds the
    # forecast's temporal component. Different rings -> different windows.
    cashout_hour: Optional[int] = None


@dataclass
class GenResult:
    complaints: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


# --- core generation ---------------------------------------------------------


def _area_coord(geo: dict, area: str, city: str) -> tuple[float, float]:
    for a in geo["areas"]:
        if a["area"] == area and a["city"] == city:
            return a["lat"], a["lng"]
    raise KeyError(f"{area}, {city} not in geo file")


def _fill_template(
    template: str, patterns: dict, rng: random.Random,
    amount_value: int, mules: list[str], area: str, city: str,
) -> str:
    fillers = patterns["fillers"]
    values = {
        "amount_text": format_amount(amount_value, rng),
        "mule": mules[0] if mules else "",
        "mule2": mules[1] if len(mules) > 1 else (mules[0] if mules else ""),
        "area": area,
        "city": city,
        "authority": rng.choice(fillers["authority"]),
        "appname": rng.choice(fillers["appname"]),
        "brand": rng.choice(fillers["brand"]),
        "bank": rng.choice(fillers["bank"]),
        "pct": rng.choice([25, 30, 40, 50, 80]),
        "decoy": rng.choice([999, 1299, 1499, 199, 2499]),
        "small": rng.choice(["500", "1000", "5000"]),
    }

    class _SafeDict(dict):
        def __missing__(self, key):
            return ""

    return template.format_map(_SafeDict(values))


def _make_complaint(
    cid: int, patterns: dict, geo: dict, rng: random.Random,
    fraud_type: str, area: str, city: str, mules: list[str],
    amount_value: int, ts: datetime, jitter: float, tag: str,
    cashout_area: str = "", cashout_city: str = "", cashout_hour: Optional[int] = None,
    ts_rng: Optional[random.Random] = None,
) -> dict:
    template = rng.choice(patterns["patterns"][fraud_type])
    text = _fill_template(template, patterns, rng, amount_value, mules, area, city)
    lat, lng = _area_coord(geo, area, city)
    lat += rng.uniform(-jitter, jitter)
    lng += rng.uniform(-jitter, jitter)

    # Cash-out location: where the mule withdraws (distinct from the victim).
    # Rings concentrate at a hub; unaffiliated complaints scatter to a random
    # area (no hub concentration). Tight jitter so hubs cluster clearly.
    if cashout_area and cashout_city:
        co_area, co_city = cashout_area, cashout_city
    else:
        pick = rng.choice(geo["areas"])
        co_area, co_city = pick["area"], pick["city"]
    co_lat, co_lng = _area_coord(geo, co_area, co_city)
    co_lat += rng.uniform(-0.01, 0.01)
    co_lng += rng.uniform(-0.01, 0.01)

    # Cash-out TIMESTAMP (separate from incident_timestamp so activity recency is
    # untouched). Rings cash out in a characteristic hour-of-day band (a daily-
    # rhythm modelling assumption); others scatter. Kept on the incident date so
    # the cash-out age stays plausible relative to the report.
    # IMPORTANT: these draws use a SEPARATE rng so the main stream — and thus every
    # activity-relevant field (singleton placement etc.) — is byte-identical to
    # before this feature, keeping the verified activity rankings unchanged.
    trng = ts_rng or rng
    if cashout_hour is not None:
        h = int(round(trng.gauss(cashout_hour, 0.8))) % 24
        co_ts = ts.replace(hour=h, minute=trng.randint(0, 59), second=0, microsecond=0)
    else:
        co_ts = ts + timedelta(hours=trng.uniform(-6, 6))

    return {
        "id": cid,
        "raw_text": text,
        "amount": amount_value,
        "currency": "INR",
        "fraud_type": fraud_type,
        "mule_identifiers": list(mules),
        "victim_location_text": f"{area}, {city}",
        "victim_lat": round(lat, 5),
        "victim_lng": round(lng, 5),
        # cash-out (withdrawal) location — INFERRED mule cash-out, not victim loc
        "cashout_location_text": f"{co_area}, {co_city}",
        "cashout_lat": round(co_lat, 5),
        "cashout_lng": round(co_lng, 5),
        "cashout_timestamp": co_ts.isoformat(),
        "incident_timestamp": ts.isoformat(),
        "narrative_summary": "",
        "is_synthetic": True,
        "_gen_tag": tag,  # provenance for the summary/QA only; not part of §7
    }


def generate(n_total: int = 450, seed: int = 42) -> GenResult:
    rng = random.Random(seed)
    # Dedicated RNG for cash-out timestamp draws so the MAIN stream (and every
    # activity-relevant field) stays identical to before this feature.
    ts_rng = random.Random(seed + 4242)
    geo = json.loads(GEO_PATH.read_text(encoding="utf-8"))
    patterns = json.loads(PATTERNS_PATH.read_text(encoding="utf-8"))
    now = datetime.now()

    def _amt(rng: random.Random, lo: int, hi: int, step: int = 5000) -> int:
        return rng.randrange(lo, hi + 1, step)

    # --- reused-mule pool, split across chains of different character, now
    #     distributed across MULTIPLE STATES so the national map shows several
    #     differentiated hotspots. Mumbai metro deliberately keeps TWO chains
    #     (A Andheri + G Borivali) plus the Dadar decoy rings so city-level
    #     drill-down still shows depth. A/B/C are unchanged (26/9/18) so the
    #     verified linking/scoring behaviour is preserved. ------------------
    chain_mules = {
        "A_large_stale": [_rand_upi(rng), _rand_phone(rng), _rand_account(rng)],
        "B_small_hot": ["quickwealth.pay@ybl", _rand_upi(rng)],
        "C_medium_diffuse": [_rand_upi(rng), _rand_phone(rng), _rand_upi(rng)],
        "D_delhi_hot": [_rand_upi(rng), _rand_phone(rng)],
        "E_blr_medium": [_rand_upi(rng), _rand_account(rng), _rand_upi(rng)],
        "F_hyd_hot": [_rand_upi(rng), _rand_phone(rng)],
        "G_mumbai_medium": [_rand_upi(rng), _rand_phone(rng)],
    }

    # Reserve every "meaningful" identifier so random singleton/noise mules can
    # never accidentally collide with a chain mule (or each other). Decoy ids are
    # added to this set when the decoys are generated, below.
    used_mules: set[str] = {m for mules in chain_mules.values() for m in mules}

    clusters = [
        # --- Maharashtra ---
        ClusterSpec(
            name="A_large_stale", character="large but stale",
            fraud_type="digital_arrest", area="Andheri", city="Mumbai",
            mules=chain_mules["A_large_stale"], n=26,
            recency_hours=(46.0, 71.0), jitter=0.012,
            cashout_area="Karol Bagh", cashout_city="New Delhi", cashout_hour=15,
        ),
        ClusterSpec(
            name="B_small_hot", character="small but red-hot / recent",
            fraud_type="fake_trading_app", area="Hinjewadi", city="Pune",
            mules=chain_mules["B_small_hot"], n=9,
            recency_hours=(0.5, 6.0), jitter=0.006,
            cashout_area="Salt Lake", cashout_city="Kolkata", cashout_hour=7,
        ),
        ClusterSpec(
            name="C_medium_diffuse", character="medium, diffuse, spread in time",
            fraud_type="otp_scam", area="Thane", city="Thane",
            mules=chain_mules["C_medium_diffuse"], n=18,
            recency_hours=(2.0, 70.0), jitter=0.03,
            cashout_area="Gachibowli", cashout_city="Hyderabad", cashout_hour=22,
        ),
        ClusterSpec(
            name="G_mumbai_medium", character="medium (2nd Mumbai chain for metro depth)",
            fraud_type="upi_fraud", area="Borivali", city="Mumbai",
            mules=chain_mules["G_mumbai_medium"], n=12,
            recency_hours=(5.0, 60.0), jitter=0.012,
            cashout_area="Gachibowli", cashout_city="Hyderabad", cashout_hour=11,
        ),
        # --- Delhi ---
        ClusterSpec(
            name="D_delhi_hot", character="small but red-hot / recent",
            fraud_type="digital_arrest", area="Connaught Place", city="New Delhi",
            mules=chain_mules["D_delhi_hot"], n=11,
            recency_hours=(0.5, 8.0), jitter=0.01,
            cashout_area="Salt Lake", cashout_city="Kolkata", cashout_hour=20,
        ),
        # --- Karnataka ---
        ClusterSpec(
            name="E_blr_medium", character="medium, diffuse",
            fraud_type="investment_scam", area="Koramangala", city="Bengaluru",
            mules=chain_mules["E_blr_medium"], n=15,
            recency_hours=(3.0, 55.0), jitter=0.02,
            cashout_area="Karol Bagh", cashout_city="New Delhi", cashout_hour=2,
        ),
        # --- Telangana ---
        ClusterSpec(
            name="F_hyd_hot", character="small but red-hot / recent",
            fraud_type="kyc_fraud", area="Hitech City", city="Hyderabad",
            mules=chain_mules["F_hyd_hot"], n=8,
            recency_hours=(0.5, 5.0), jitter=0.008,
            cashout_area="Salt Lake", cashout_city="Kolkata", cashout_hour=16,
        ),
    ]

    result = GenResult()
    cid = 1

    # --- chain complaints ----------------------------------------------------
    for spec in clusters:
        for _ in range(spec.n):
            # each chain complaint reuses 1-2 mules from the pool (+ maybe a
            # unique one, to mimic real data where a mule is shared but the
            # victim also names an extra number)
            k = rng.choice([1, 1, 2])
            mules = rng.sample(spec.mules, k=min(k, len(spec.mules)))
            if rng.random() < 0.15:
                mules = mules + [_unique_mule(rng, used_mules)]  # extra unique noise id
            hours_ago = rng.uniform(*spec.recency_hours)
            ts = now - timedelta(hours=hours_ago)
            amt = _amt(rng, 30000, 900000)
            result.complaints.append(
                _make_complaint(
                    cid, patterns, geo, rng, spec.fraud_type, spec.area,
                    spec.city, mules, amt, ts, spec.jitter, tag=f"chain:{spec.name}",
                    cashout_area=spec.cashout_area, cashout_city=spec.cashout_city,
                    cashout_hour=spec.cashout_hour, ts_rng=ts_rng,
                )
            )
            cid += 1

    # --- near-miss decoy pairs (must NOT link) -------------------------------
    # Each pair has a REAL id and a look-alike DECOY id belonging to a DIFFERENT
    # actor. BOTH sides must appear in the data, otherwise there is nothing for
    # linking to be tested against. `real_already_in_chain` marks a real id that
    # is already seeded elsewhere (cluster B's mule), so we only emit its decoy.
    decoy_pairs = [
        ("quickwealth.pay@ybl", "quickwealth.pays@ybl", "Hinjewadi", "Pune",
         "fake_trading_app", True),
        ("9820011223", "9820011232", "Dadar", "Mumbai", "upi_fraud", False),
        # national decoy — tests linking precision in a different state
        ("8123456789", "8123456798", "Whitefield", "Bengaluru", "upi_fraud", False),
    ]
    decoy_records = []
    for real_id, decoy_id, area, city, ftype, real_already in decoy_pairs:
        ids_to_seed = [decoy_id]
        if not real_already:
            ids_to_seed.append(real_id)  # seed the real side too, as its own actor
        for mid in ids_to_seed:
            used_mules.add(mid)  # reserve so no singleton randomly reuses it
            for _ in range(rng.choice([2, 3])):
                ts = now - timedelta(hours=rng.uniform(4, 60))
                amt = _amt(rng, 20000, 300000)
                rec = _make_complaint(
                    cid, patterns, geo, rng, ftype, area, city, [mid],
                    amt, ts, 0.01, tag="decoy", ts_rng=ts_rng,
                )
                result.complaints.append(rec)
                decoy_records.append(rec["id"])
                cid += 1

    # --- unrelated same-area noise (same area as a chain, no shared mule,
    #     different MO) so proximity alone can't chain -------------------------
    same_area_noise = []
    noise_specs = [
        ("Andheri", "Mumbai", "job_scam"),           # inside cluster A's area
        ("Hinjewadi", "Pune", "loan_app"),           # inside cluster B's area
        ("Thane", "Thane", "kyc_fraud"),             # inside cluster C's area
        ("Connaught Place", "New Delhi", "loan_app"),  # inside cluster D's area
        ("Koramangala", "Bengaluru", "job_scam"),      # inside cluster E's area
        ("Hitech City", "Hyderabad", "otp_scam"),      # inside cluster F's area
    ]
    for area, city, ftype in noise_specs:
        for _ in range(rng.choice([3, 4])):
            ts = now - timedelta(hours=rng.uniform(1, 71))
            amt = _amt(rng, 15000, 200000)
            rec = _make_complaint(
                cid, patterns, geo, rng, ftype, area, city,
                [_unique_mule(rng, used_mules)],
                amt, ts, 0.012, tag="same_area_noise", ts_rng=ts_rng,
            )
            result.complaints.append(rec)
            same_area_noise.append(rec["id"])
            cid += 1

    # --- singleton / background complaints (unique mules, scattered) ---------
    singleton_ids = []
    all_areas = [(a["area"], a["city"]) for a in geo["areas"]]
    all_ftypes = list(patterns["patterns"].keys())
    while cid <= n_total:
        area, city = rng.choice(all_areas)
        ftype = rng.choice(all_ftypes)
        has_mule = rng.random() < 0.85  # some complaints name no identifier
        mules = [_unique_mule(rng, used_mules)] if has_mule else []
        ts = now - timedelta(hours=rng.uniform(0.2, 72.0))
        amt = _amt(rng, 10000, 800000)
        rec = _make_complaint(
            cid, patterns, geo, rng, ftype, area, city, mules, amt, ts,
            0.02, tag="singleton", ts_rng=ts_rng,
        )
        result.complaints.append(rec)
        singleton_ids.append(rec["id"])
        cid += 1

    # --- meta / summary ------------------------------------------------------
    result.meta = {
        "generated_at": now.isoformat(),
        "seed": seed,
        "total": len(result.complaints),
        "is_synthetic": True,
        "mule_pool": chain_mules,
        "clusters": [
            {
                "name": s.name,
                "character": s.character,
                "fraud_type": s.fraud_type,
                "location": f"{s.area}, {s.city}",
                "n": s.n,
                "recency_hours": s.recency_hours,
                "shared_mules": s.mules,
            }
            for s in clusters
        ],
        "decoy_pairs": [
            {"real": r, "decoy": d, "area": f"{a}, {c}"}
            for r, d, a, c, _ftype, _ra in decoy_pairs
        ],
        "counts": {
            "chain_complaints": sum(s.n for s in clusters),
            "decoy_complaints": len(decoy_records),
            "same_area_noise": len(same_area_noise),
            "singletons": len(singleton_ids),
        },
    }
    return result


# --- output ------------------------------------------------------------------


def write_json(result: GenResult, path: Path = OUT_PATH) -> None:
    payload = {
        "_note": "SYNTHETIC DEMO DATA (SPEC §2.3). Not real victim data.",
        "meta": result.meta,
        "complaints": result.complaints,
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def insert_db(result: GenResult) -> int:
    """Direct DB insert path (SPEC §9 alternative output)."""
    sys.path.insert(0, str(DATA_DIR.parent))
    from backend.db import get_session, init_db
    from backend.models import ExtractedComplaint

    init_db()
    inserted = 0
    with get_session() as session:
        for c in result.complaints:
            session.add(
                ExtractedComplaint(
                    raw_text=c["raw_text"],
                    amount=c["amount"],
                    currency=c["currency"],
                    fraud_type=c["fraud_type"],
                    mule_identifiers=c["mule_identifiers"],
                    victim_location_text=c["victim_location_text"],
                    victim_lat=c["victim_lat"],
                    victim_lng=c["victim_lng"],
                    incident_timestamp=datetime.fromisoformat(c["incident_timestamp"]),
                    narrative_summary=c["narrative_summary"],
                    is_synthetic=True,
                )
            )
            inserted += 1
        session.commit()
    return inserted


def _print_summary(result: GenResult) -> None:
    m = result.meta
    print("\n=== SYNTHETIC DATASET SUMMARY ===")
    print(f"total complaints: {m['total']}  (seed={m['seed']})")
    print(f"\nreused-mule pool ({len(m['mule_pool'])} chains across multiple states):")
    for name, mules in m["mule_pool"].items():
        print(f"  {name}: {mules}")
    print("\nchains by character:")
    for c in m["clusters"]:
        lo, hi = c["recency_hours"]
        print(f"  [{c['name']}] {c['character']}")
        print(f"      {c['n']} complaints · {c['fraud_type']} · {c['location']} "
              f"· latest {lo:.0f}-{hi:.0f}h ago")
    print("\ndecoy near-miss pairs (must NOT link):")
    for d in m["decoy_pairs"]:
        print(f"  REAL {d['real']}   vs   DECOY {d['decoy']}   @ {d['area']}")
    ct = m["counts"]
    print(f"\ncounts: chain={ct['chain_complaints']}  decoy={ct['decoy_complaints']}  "
          f"same_area_noise={ct['same_area_noise']}  singleton={ct['singletons']}")
    no_mule = sum(1 for c in result.complaints if not c["mule_identifiers"])
    print(f"complaints naming NO identifier: {no_mule}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=450)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--insert", action="store_true", help="also insert into the DB")
    ap.add_argument("--samples", type=int, default=0, help="print N sample raw texts")
    args = ap.parse_args()

    result = generate(n_total=args.n, seed=args.seed)
    write_json(result)
    _print_summary(result)
    print(f"\nwrote {OUT_PATH}")

    if args.samples:
        print(f"\n=== {args.samples} SAMPLE COMPLAINTS ===")
        rng = random.Random(args.seed + 1)
        for c in rng.sample(result.complaints, k=min(args.samples, len(result.complaints))):
            print(f"\n--- id {c['id']} [{c['_gen_tag']}] {c['fraud_type']} "
                  f"@ {c['victim_location_text']} ---")
            print(c["raw_text"])

    if args.insert:
        count = insert_db(result)
        print(f"\ninserted {count} complaints into the DB")


if __name__ == "__main__":
    main()
