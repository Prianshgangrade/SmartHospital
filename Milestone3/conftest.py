"""Repo-root conftest: repo root on sys.path; shared fixtures from common."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

pytest_plugins = ["common.testing_fixtures"]
