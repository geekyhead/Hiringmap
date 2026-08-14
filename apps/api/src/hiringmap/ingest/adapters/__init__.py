"""Source adapters.

Tier 1 (public ATS board APIs) are implemented. Tier 4 files are stubs that
document what a signed data partnership would plug into.
"""

from hiringmap.ingest.adapters.ashby import AshbyAdapter
from hiringmap.ingest.adapters.greenhouse import GreenhouseAdapter
from hiringmap.ingest.adapters.jsearch import JSearchAdapter
from hiringmap.ingest.adapters.lever import LeverAdapter
from hiringmap.ingest.adapters.personio import PersonioAdapter
from hiringmap.ingest.adapters.recruitee import RecruiteeAdapter
from hiringmap.ingest.adapters.workable import WorkableAdapter
from hiringmap.ingest.adapters.workday import WorkdayAdapter

__all__ = [
    "AshbyAdapter",
    "GreenhouseAdapter",
    "JSearchAdapter",
    "LeverAdapter",
    "PersonioAdapter",
    "RecruiteeAdapter",
    "WorkableAdapter",
    "WorkdayAdapter",
]
