"""Known facts about the Superstore data, checked against the CSV."""

import pytest

from superstore_agent.data import load_sales


@pytest.fixture(scope="module")
def sales():
    return load_sales()


def test_size(sales):
    assert len(sales) == 9994
    assert sales["order_id"].nunique() == 5009
    assert sales["customer_id"].nunique() == 793
    assert sales["state"].nunique() == 49
    assert not sales.isna().any().any()


def test_sales_and_margin_by_year(sales):
    by_year = sales.groupby(sales["order_date"].dt.year)[["sales", "profit"]].sum()
    assert by_year["sales"].round().to_dict() == {
        2014: 484247,
        2015: 470533,
        2016: 609206,
        2017: 733215,
    }
    margin = by_year["profit"] / by_year["sales"] * 100
    assert margin.round(1).to_dict() == {2014: 10.2, 2015: 13.1, 2016: 13.4, 2017: 12.7}


def test_sales_and_profit_by_region(sales):
    by_region = sales.groupby("region")[["sales", "profit"]].sum().round()
    assert by_region["sales"].to_dict() == {
        "West": 725458,
        "East": 678781,
        "Central": 501240,
        "South": 391722,
    }
    assert by_region["profit"].to_dict() == {
        "West": 108418,
        "East": 91523,
        "South": 46749,
        "Central": 39706,
    }


def test_postal_codes_keep_leading_zeros(sales):
    assert (sales["postal_code"].str.len() == 5).all()
    padded = sales.loc[sales["postal_code"].str.startswith("0"), "state"]
    assert set(padded) == {
        "Connecticut",
        "Maine",
        "Massachusetts",
        "New Hampshire",
        "New Jersey",
        "Rhode Island",
        "Vermont",  # the only state whose zeros survived in the file
    }


def test_known_traps_are_still_there(sales):
    """A product ID does not identify one product, nor does order plus product one line."""
    assert (sales.groupby("product_id")["product_name"].nunique() > 1).sum() == 32
    assert sales.duplicated(["order_id", "product_id"]).sum() == 8
