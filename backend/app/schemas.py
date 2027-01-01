from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, Field, HttpUrl, field_validator, AwareDatetime


def now():
    return datetime.now(timezone.utc)


class Settings(BaseModel):
    latitude: float = Field(43.6532, ge=-90, le=90)
    longitude: float = Field(-79.3832, ge=-180, le=180)
    radius: float = Field(10, gt=0, le=100)
    ebay_postal_code: str = ""
    minimum_asking: float = Field(100, ge=0)
    maximum_fraction: float = Field(.70, gt=0, le=.70)
    minimum_profit: float = Field(20, ge=0)
    minimum_roi: float = Field(15, ge=0)
    maximum_purchase: float = Field(500, gt=0)
    daily_limit: float = Field(500, ge=0)
    monthly_limit: float = Field(2000, ge=0)
    minimum_confidence: float = Field(.8, ge=0, le=1)
    maximum_risk: float = Field(.35, ge=0, le=1)
    manual_verification_value: float = Field(500, gt=0)
    poll_seconds: int = Field(300, ge=60)
    keywords: list[str] = ["pokemon", "pokémon", "binder", "booster box", "elite trainer box"]
    mode: Literal["monitoring", "approval", "autonomous"] = "approval"
    emergency_stop: bool = False
    notifications: bool = True
    selling_fee: float = Field(.13, ge=0, le=1)
    shipping: float = Field(8, ge=0)
    transportation_per_km: float = Field(.5, ge=0)
    other_expenses: float = Field(0, ge=0)

    @field_validator("ebay_postal_code")
    @classmethod
    def canadian_postal_code(cls, value):
        import re
        code = value.strip().upper().replace(" ", "")
        if code and not re.fullmatch(r"[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z]\d[ABCEGHJ-NPRSTV-Z]\d", code):
            raise ValueError("Enter a Canadian postal code")
        return code


class Card(BaseModel):
    name: str
    pokemon: str = ""
    set_name: str = ""
    collector_number: str = ""
    catalog_id: str = ""
    release_year: int | None = None
    rarity: str = ""
    language: str = ""
    edition: str = ""
    variant: str = ""
    holo: str = ""
    condition: str = ""
    grading_company: str = ""
    grade: float | None = None
    quantity: int = Field(1, ge=1, le=10000)
    confidence: float = Field(0, ge=0, le=1)
    product_type: Literal["raw", "graded", "sealed"] = "raw"


class Identification(BaseModel):
    cards: list[Card]
    complete: bool = False
    notes: str = ""


class ListingInput(BaseModel):
    provider: Literal["manual", "notification", "simulation", "serpapi", "ebay"] = "manual"
    external_id: str = Field(min_length=1, max_length=200)
    title: str
    description: str = ""
    asking: float = Field(ge=0)
    images: list[HttpUrl] = []
    url: HttpUrl | None = None
    seller_reference: str = ""
    location_label: str = ""
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    uncertainty_km: float | None = Field(None, ge=0)
    published_at: datetime | None = None
    expires_at: AwareDatetime | None = None
    available: bool = True


class Comparable(BaseModel):
    card: Card
    amount_cad: float = Field(gt=0)
    source: str
    url: HttpUrl | None = None
    sold_at: datetime
    retrieved_at: datetime = Field(default_factory=now)
    kind: Literal["completed_sale", "aggregate"] = "completed_sale"


class SellerEvent(BaseModel):
    event_id: str = Field(min_length=1, max_length=200)
    reply_to: str | None = None
    message: str = Field(min_length=1, max_length=5000)
    asking: float | None = Field(None, gt=0, allow_inf_nan=False)
    accepted: bool = False
    declined: bool = False
