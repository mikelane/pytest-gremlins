"""Importing the cache versions module leaves the URL and network stack unloaded.

Every gremlin process loads the plugin, which imports ``cache/versions.py``. ``urllib.request`` pulls in
``http.client``, ``ssl`` and ``email``, which cost each gremlin process several milliseconds. Only the parent's cache
fingerprint reads an editable install's ``direct_url.json``, so the URL helpers are imported where that happens.
"""

from __future__ import annotations

import subprocess
import sys

import pytest


@pytest.mark.medium
class DescribeVersionsImportCost:
    @pytest.mark.parametrize('network_module', ['urllib.request', 'http.client', 'ssl'])
    def it_imports_without_loading_a_network_module(self, network_module: str) -> None:
        code = f'import sys\nimport pytest_gremlins.cache.versions\nprint({network_module!r} in sys.modules)\n'
        result = subprocess.run([sys.executable, '-I', '-c', code], capture_output=True, text=True, check=False)

        assert (result.returncode, result.stdout.strip()) == (0, 'False'), result.stderr
