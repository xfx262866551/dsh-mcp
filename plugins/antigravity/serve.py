"""Launch the adjacent development bridge from an assembled plugin."""
import os
os.environ["DSH_MCP_PLUGIN_MODE"] = "1"
from dsh_mcp.__main__ import main

if __name__ == "__main__":
    main()
