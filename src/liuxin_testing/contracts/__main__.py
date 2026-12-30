import argparse
import unittest

from liuxin_testing import Run

from .metadata import suite

parser = argparse.ArgumentParser()
parser.add_argument("--target", choices=["alpha", "metadata"], required=True)
args = parser.parse_args()
with Run():
    result = unittest.TextTestRunner(verbosity=2).run(suite(args.target))
raise SystemExit(0 if result.wasSuccessful() else 1)
