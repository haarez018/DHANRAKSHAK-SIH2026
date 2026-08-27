import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    llm_backend: str
    ollama_url: str
    ollama_model: str
    anthropic_api_key: str
    anthropic_model: str
    db_path: str
    # --- Component 3: scoring / clustering (visible + tunable, §6) ---
    # activity_score = w_recency*recency + w_size*size + w_linkage*linkage.
    # Weights must sum to 1.0 so the score stays in [0,1] and is interpretable.
    score_w_recency: float
    score_w_size: float
    score_w_linkage: float
    # recency_factor = 0.5 ** (hours_since_latest / recency_half_life_hours)
    recency_half_life_hours: float
    # DBSCAN over complaint coordinates (haversine). eps in kilometres.
    dbscan_eps_km: float
    dbscan_min_samples: int
    # --- Spatiotemporal cash-out forecast (likelihood %, visible + tunable) ---
    # likelihood = w_spatial*spatial + w_temporal*temporal + w_recency*recency
    pred_w_spatial: float
    pred_w_temporal: float
    pred_w_recency: float


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "")
    if raw.strip() == "":
        return default
    return float(raw)


def _load() -> Settings:
    backend = os.getenv("LLM_BACKEND", "ollama").strip().lower()
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()

    if backend == "claude" and not key:
        raise RuntimeError(
            "LLM_BACKEND=claude but ANTHROPIC_API_KEY is empty. "
            "Set the key in .env, or switch LLM_BACKEND to 'ollama'."
        )

    w_recency = _env_float("SCORE_W_RECENCY", 0.40)
    w_size = _env_float("SCORE_W_SIZE", 0.25)
    w_linkage = _env_float("SCORE_W_LINKAGE", 0.35)
    weight_sum = w_recency + w_size + w_linkage
    if abs(weight_sum - 1.0) > 1e-6:
        raise RuntimeError(
            f"Scoring weights must sum to 1.0, got {weight_sum:.4f} "
            f"(recency={w_recency}, size={w_size}, linkage={w_linkage})."
        )

    return Settings(
        llm_backend=backend,
        ollama_url=os.getenv("OLLAMA_URL", "http://localhost:11434"),
        ollama_model=os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        anthropic_api_key=key,
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6"),
        db_path=os.getenv("DB_PATH", "data/dhanrakshak.db"),
        score_w_recency=w_recency,
        score_w_size=w_size,
        score_w_linkage=w_linkage,
        recency_half_life_hours=_env_float("RECENCY_HALF_LIFE_HOURS", 24.0),
        dbscan_eps_km=_env_float("DBSCAN_EPS_KM", 3.0),
        dbscan_min_samples=int(_env_float("DBSCAN_MIN_SAMPLES", 3)),
        pred_w_spatial=_env_float("PRED_W_SPATIAL", 0.40),
        pred_w_temporal=_env_float("PRED_W_TEMPORAL", 0.35),
        pred_w_recency=_env_float("PRED_W_RECENCY", 0.25),
    )


settings = _load()
