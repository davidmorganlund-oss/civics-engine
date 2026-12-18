"""Engine tests run as one state at a time: CIVICS_STATE picks the fixture
(default "or"). The connectors are shared, so most tests don't care which."""
import os
from pathlib import Path

os.environ.setdefault("CIVICS_SITE", str(Path(__file__).parent / "fixtures" / os.environ.get("CIVICS_STATE", "or")))
