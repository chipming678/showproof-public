import unittest

from intervals import gaps, merge_intervals, total_covered


class TestIntervalsExtra(unittest.TestCase):
    def test_zero_length_dropped(self):
        self.assertEqual(merge_intervals([(4, 4)]), [])
        self.assertEqual(merge_intervals([(4, 4), (4, 6)]), [(4, 6)])

    def test_gaps_clip_to_bounds(self):
        self.assertEqual(gaps([(-10, 2), (8, 99)], 0, 10), [(2, 8)])

    def test_gaps_invalid_bounds(self):
        with self.assertRaises(ValueError):
            gaps([], 5, 5)

    def test_input_not_mutated(self):
        xs = [(5, 7), (1, 3)]
        merge_intervals(xs)
        self.assertEqual(xs, [(5, 7), (1, 3)])


if __name__ == "__main__":
    unittest.main()
