import unittest
from datetime import date

import pandas as pd

from dashboard.questions import coverage_by_site


class SiteCoverageTests(unittest.TestCase):
    def test_room_span_separates_missing_night_only_and_outside_dates(self):
        rows = [(1, "a", 2), (1, "a", 4), (1, "a", 5), (1, "b", 3),
                (2, "a", 1), (2, "c", 7)]
        full = pd.DataFrame([(s, r, date(2020, 1, d)) for s, r, d in rows],
                            columns=["site_id", "room_id", "day"])
        daytime = full.iloc[[0, 2, 3, 4]]
        stats = coverage_by_site(full, daytime, {1}).loc[1]
        self.assertEqual(stats.to_dict(), dict(before=3, after=6, span=5,
                                             missing=1, outside=1, observed=3))
