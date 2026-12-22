import unittest

from intervals import gaps, merge_intervals, total_covered


class TestIntervals(unittest.TestCase):
    def test_touching_intervals_merge(self):
        self.assertEqual(merge_intervals([(1, 3), (3, 5)]), [(1, 5)])

    def test_unsorted_and_nested(self):
        self.assertEqual(
            merge_intervals([(5, 7), (1, 10), (2, 3)]), [(1, 10)])

    def test_empty(self):
        self.assertEqual(merge_intervals([]), [])
        self.assertEqual(total_covered([]), 0)

    def test_total_covered_counts_overlap_once(self):
        self.assertEqual(total_covered([(1, 4), (2, 6), (10, 12)]), 7)

    def test_gaps_basic(self):
        self.assertEqual(
            gaps([(1, 3), (5, 9)], 0, 10), [(0, 1), (3, 5), (9, 10)])

    def test_invalid_interval_raises(self):
        with self.assertRaises(ValueError):
            merge_intervals([(5, 2)])


if __name__ == "__main__":
    unittest.main()
