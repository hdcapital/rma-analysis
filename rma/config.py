"""Settings for the RateMyAgent collectors. Edit here, not in the code."""
import os

BASE = "https://www.ratemyagent.com.au"

# The crawler always identifies itself honestly. This is the name Renowned
# should allowlist in their bot protection.
USER_AGENT = os.environ.get(
    "RMA_USER_AGENT", "hdcp-research-bot/1.0 (+https://hdcp.com.au)"
)

# Seconds to wait between requests (per process). Agree a rate with Renowned.
SITEMAP_DELAY = float(os.environ.get("RMA_SITEMAP_DELAY", "0.5"))
PROFILE_DELAY = float(os.environ.get("RMA_PROFILE_DELAY", "2.0"))

# Sitemap groups that are counted and summarised but whose full URL lists are
# too big to commit to git (they go to a GitHub Release instead).
BULK_GROUPS_PREFIXES = ("sales-listings", "leasing-listings", "properties")

# The property sitemap is ~670 files / ~6.7m URLs. Set RMA_SKIP_PROPERTIES=1
# to skip it for a quicker run.
SKIP_PROPERTIES = os.environ.get("RMA_SKIP_PROPERTIES", "0") == "1"

DATA_DIR = os.environ.get("RMA_DATA_DIR", "data")
