"""The tests. From the root of the project: python3 -m unittest

They need nothing but Python. The ones that make video are skipped when there is no ffmpeg, unless IPTVD_TEST_ALL=1.
"""
import os

# Whoever runs them keeps their passwords, their trash and their sleep; and the waits between attempts are short.
os.environ.update(IPTVD_SECRET_BACKEND="memory", IPTVD_TRASH_BIN="", IPTVD_AWAKE_BIN="", IPTVD_AIRDROP_BIN="",
                  IPTVD_RETRY_SCALE="0.02", IPTVD_LINE_RECHECK_S="0.3")
