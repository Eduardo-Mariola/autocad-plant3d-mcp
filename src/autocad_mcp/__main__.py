"""Entry point: python -m autocad_mcp"""

# Preload numpy: loading its DLLs lazily while the stdio reader thread blocks on stdin deadlocks on Windows.
import numpy  # noqa: F401

from autocad_mcp.server import main

main()
