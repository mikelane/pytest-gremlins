"""Keeps this repository's test run out of the recipe fixture projects.

Each directory here is a user's project that tests/docs/test_cookbook_recipes.py copies and runs on its own. Its tests
import modules that exist only in that copy.
"""

collect_ignore_glob = ['*']
