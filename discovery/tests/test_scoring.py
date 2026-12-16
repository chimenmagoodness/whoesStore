from django.test import TestCase

from discovery.scoring import bayesian_rating, blend, is_africa, is_nigeria, log_normalize


class ScoringTests(TestCase):
    def test_bayesian_shrinks_low_count(self):
        # One 5-star review is pulled toward the prior.
        low = bayesian_rating(5, 1, 4.0, weight=5)
        high = bayesian_rating(5, 50, 4.0, weight=5)
        self.assertLess(low, high)
        self.assertGreaterEqual(low, 4.0)

    def test_bayesian_zero_count_returns_prior(self):
        self.assertEqual(bayesian_rating(0, 0, 4.2), 4.2)

    def test_log_normalize_bounds(self):
        self.assertEqual(log_normalize(0, 100), 0.0)
        self.assertEqual(log_normalize(100, 100), 1.0)
        self.assertEqual(log_normalize(50, 0), 0.0)

    def test_blend_is_bounded_0_100(self):
        score = blend({'a': 1.0, 'b': 0.0}, {'a': 0.5, 'b': 0.5})
        self.assertEqual(score, 50.0)
        self.assertGreaterEqual(blend({'a': 2.0}, {'a': 1.0}), 0.0)
        self.assertLessEqual(blend({'a': 2.0}, {'a': 1.0}), 100.0)

    def test_geography(self):
        self.assertTrue(is_nigeria('NG'))
        self.assertTrue(is_africa('GH'))
        self.assertFalse(is_africa('US'))