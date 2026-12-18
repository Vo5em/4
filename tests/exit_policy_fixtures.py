"""Pre-ATR/bps fixtures intentionally exercise the supported legacy mode."""
from unittest.mock import patch
from script.atr_exits import CONFIG,LEGACY

def use_legacy_exit_policy(testcase):
    policy=patch.dict(CONFIG,{'mode':LEGACY})
    policy.start();testcase.addCleanup(policy.stop)
