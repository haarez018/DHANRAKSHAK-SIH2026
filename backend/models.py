from datetime import datetime
from enum import Enum
from typing import Optional

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel


class FraudType(str, Enum):
    digital_arrest = "digital_arrest"
    upi_fraud = "upi_fraud"
    investment_scam = "investment_scam"
    fake_trading_app = "fake_trading_app"
    loan_app = "loan_app"
    otp_scam = "otp_scam"
    kyc_fraud = "kyc_fraud"
    job_scam = "job_scam"
    other = "other"


class ExtractedComplaint(SQLModel, table=True):
    __tablename__ = "extracted_complaint"

    id: Optional[int] = Field(default=None, primary_key=True)
    raw_text: str
    amount: Optional[float] = None
    currency: str = "INR"
    fraud_type: FraudType = Field(default=FraudType.other)
    mule_identifiers: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False, default=list)
    )
    victim_location_text: Optional[str] = None
    victim_lat: Optional[float] = None
    victim_lng: Optional[float] = None
    # Inferred mule cash-out location (distinct from victim). Populated for
    # synthetic ring data; a PRODUCTION INTEGRATION POINT would derive it from
    # mule-account/withdrawal signals. NOT a confirmed withdrawal.
    cashout_location_text: Optional[str] = None
    cashout_lat: Optional[float] = None
    cashout_lng: Optional[float] = None
    # Modeled mule cash-out time (characteristic hour-of-day band); separate from
    # incident_timestamp so activity recency is unaffected. Feeds the forecast.
    cashout_timestamp: Optional[datetime] = None
    incident_timestamp: Optional[datetime] = None
    narrative_summary: str = ""
    # §2 constraint: all demo records must be flagged synthetic.
    is_synthetic: bool = True
    # Data-quality flags surfaced for a human (e.g. amount_narrative_mismatch,
    # §8). Never silently corrected — see brief/analyze.
    flags: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False, default=list)
    )


class Chain(SQLModel, table=True):
    __tablename__ = "chain"

    chain_id: Optional[int] = Field(default=None, primary_key=True)
    complaint_ids: list[int] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False, default=list)
    )
    shared_identifiers: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False, default=list)
    )
    total_amount: float = 0.0
    member_count: int = 0
    earliest: Optional[datetime] = None
    latest: Optional[datetime] = None


class AuditBlock(SQLModel, table=True):
    """One block in the hash-chained tamper-evident audit ledger (see
    engine/ledger.py). NOT a distributed blockchain — a permissioned, single-
    authority append-only ledger using blockchain's hash-chaining primitive."""

    __tablename__ = "audit_ledger"

    index: int = Field(primary_key=True)  # 0 = genesis
    timestamp: str
    cluster_id: Optional[int] = None
    chain_ids: list[int] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False, default=list)
    )
    brief_hash: str = ""            # sha256 of the issued brief's content
    payload_summary: str = ""
    prev_hash: str = ""
    block_hash: str = ""


class RiskCluster(SQLModel, table=True):
    __tablename__ = "risk_cluster"

    cluster_id: Optional[int] = Field(default=None, primary_key=True)
    centroid_lat: float
    centroid_lng: float
    area_name: str
    complaint_ids: list[int] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False, default=list)
    )
    chain_ids: list[int] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False, default=list)
    )
    total_amount: float = 0.0
    activity_score: float = 0.0
    # §2: transparent breakdown so the UI can render "why flagged".
    score_breakdown: dict = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False, default=dict)
    )
