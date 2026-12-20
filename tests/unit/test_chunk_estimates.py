import unittest

from src.synchronization.coordinator import SyncCoordinator


class TestChunkEstimates(unittest.TestCase):
    def test_window_boundaries(self):
        for words, expected in [(0, 0), (1, 1), (200, 1), (201, 2),
                                (380, 2), (381, 3), (560, 3), (561, 4)]:
            with self.subTest(words=words):
                self.assertEqual(SyncCoordinator.estimate_chunks("word " * words), expected)

    def test_whitespace_is_not_counted_as_words(self):
        self.assertEqual(SyncCoordinator.estimate_chunks(" \n\t "), 0)
        self.assertEqual(SyncCoordinator.estimate_chunks("word\n\t" * 201), 2)
