"""Loading the plugin does not import the URL and HTTP stack.

Every gremlin child loads the plugin through its pytest11 entry point. ``urllib.request`` pulls in ``http.client``,
``ssl``, ``email`` and, on macOS, ``_scproxy``, which costs each child several milliseconds. Only the parent's cache
fingerprint reads an editable install's ``direct_url.json``, so the URL helpers are imported where that happens.
"""

from __future__ import annotations

import subprocess
import sys

import pytest


@pytest.mark.medium
class DescribePluginImportCost:
    def it_loads_the_plugin_without_importing_urllib_request(self) -> None:
        code = 'import sys\nimport pytest_gremlins.plugin\nprint("urllib.request" in sys.modules)\n'
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=False)

        assert (result.returncode, result.stdout.strip()) == (0, 'False'), result.stderr
