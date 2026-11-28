"""Shared locations. Data lives in ./data (override with the CARRY_DATA environment variable); script outputs go to
./output/<step>/ (override with CARRY_OUTPUT)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("CARRY_DATA", ROOT / "data"))
ALT = DATA / "alt"                      # data/alt/<SYMBOL>/{funding,spot_kline_1h,premium_index_1h,oi_1d}.parquet
UNIVERSE = DATA / "universe.parquet"    # written by carry/universe.py
OUTPUT = Path(os.environ.get("CARRY_OUTPUT", ROOT / "output"))
