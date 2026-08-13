"""Source adapters.

Tier 1 (public ATS board APIs) are implemented. Tier 4 files are stubs that
document what a signed data partnership would plug into.
"""

from hiringmap.ingest.adapters.ashby import AshbyAdapter
from hiringmap.ingest.adapters.greenhouse import GreenhouseAdapter
from hiringmap.ingest.adapters.lever import LeverAdapter

__all__ = ["AshbyAdapter", "GreenhouseAdapter", "LeverAdapter"]
