"""Loads the raw sales CSV with its known problems handled."""

from pathlib import Path

import pandas as pd

CSV_PATH = Path(__file__).resolve().parents[2] / "data" / "Sample_Superstore.csv"

DATE_FORMAT = "%m/%d/%Y"


def load_sales(path: Path = CSV_PATH) -> pd.DataFrame:
    """One row per order line, with snake_case column names."""
    df = pd.read_csv(path, encoding="latin1", dtype={"Postal Code": str})
    df.columns = [c.lower().replace(" ", "_").replace("-", "_") for c in df.columns]
    # The file itself has lost most leading zeros ("6824" for Fairfield, Connecticut).
    df["postal_code"] = df["postal_code"].str.zfill(5)
    # An explicit format, so 11/8/2016 can never be read as 11 August.
    for column in ("order_date", "ship_date"):
        df[column] = pd.to_datetime(df[column], format=DATE_FORMAT)
    return df
