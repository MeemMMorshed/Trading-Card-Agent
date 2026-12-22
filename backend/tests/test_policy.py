import pytest
from app.schemas import Settings, ListingInput, now
from app.policy import geography, maximum_offer, economics, valuation
from app.providers import demo_card, SimulationPricing


@pytest.mark.parametrize("distance,expected",[(9.9,"verified"),(10,"verified"),(10.1,"outside_radius")])
def test_boundary(distance, expected):
    from math import degrees
    settings = Settings(latitude=0,longitude=0)
    listing = ListingInput(external_id="1",title="Pokemon cards",asking=180,
                           latitude=degrees(distance/6371.0088),longitude=0,uncertainty_km=0)
    assert geography(listing,settings)[1] == expected


def test_unknown():
    assert geography(ListingInput(external_id="1",title="Pokemon",asking=100),Settings())[1]=="unknown_location"


def test_valuation():
    card = demo_card()
    assert valuation([card],[]) is None
    assert valuation([card],SimulationPricing().prices(card))["market_value"] > 0
    card.catalog_id = ""
    assert valuation([card],[]) is None


def test_cap():
    settings = Settings()
    cap = maximum_offer(200,180,2,settings)
    assert cap <= 140
    assert maximum_offer(200,100,2,settings) <= 100
    assert economics(200,cap,2,settings)["profit"] >= settings.minimum_profit
