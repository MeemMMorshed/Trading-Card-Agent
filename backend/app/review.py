"""Operator-attested evidence for one raw or graded card."""
from datetime import date, datetime, time, timezone
from typing import Annotated, Literal
from pydantic import BaseModel, Field, HttpUrl, StringConstraints, model_validator
from .schemas import Card, Comparable, Identification, now

RequiredText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Sale(BaseModel):
    source: RequiredText
    url: HttpUrl
    sold_on: date
    amount_cad: float = Field(gt=0, allow_inf_nan=False)


class ManualReview(BaseModel):
    revision: int = Field(gt=0)
    name: RequiredText
    catalog_id: RequiredText
    collector_number: RequiredText
    set_name: RequiredText
    language: RequiredText
    edition: RequiredText
    variant: RequiredText
    holo: Literal["holo", "reverse holo", "non-holo"]
    condition: RequiredText
    grading_company: str = ""
    grade: float | None = Field(None, gt=0, le=10)
    confirmed: Literal[True]
    sales: list[Sale] = Field(min_length=3, max_length=30)

    @model_validator(mode="after")
    def validate_evidence(self):
        if bool(self.grading_company.strip()) != (self.grade is not None):
            raise ValueError("Provide both grading company and grade, or leave both empty")
        urls = {str(sale.url).split("?")[0].split("#")[0].rstrip("/") for sale in self.sales}
        if len(urls) != len(self.sales):
            raise ValueError("Each sale needs a distinct source URL")
        if any(sale.sold_on > now().date() or sale.source.casefold() == "simulation" for sale in self.sales):
            raise ValueError("Use completed, non-simulated sales")
        return self

    def evidence(self):
        card = Card(**self.model_dump(exclude={"sales", "revision", "confirmed"}),
                    confidence=1, product_type="graded" if self.grade else "raw")
        identity = Identification(cards=[card], complete=True, notes="Operator-verified single card")
        sales = [Comparable(card=card, source=sale.source, url=sale.url, amount_cad=sale.amount_cad,
                            sold_at=datetime.combine(sale.sold_on, time.min, timezone.utc))
                 for sale in self.sales]
        return identity, sales
