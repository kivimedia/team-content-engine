"""A client never reads "PC worker": it is our machine, not theirs.

14-Dec, James on the new-client test: the chat said "It runs on your PC worker", which
means nothing to a client. Every line a client can see says what happens instead
("Your script is being written"). Ziv's own dashboard keeps its words.
"""

import re
from pathlib import Path

API = Path(__file__).resolve().parents[2] / "src" / "tce"
CLIENT_FILES = [
    "api/recording.js", "api/workspace.js", "api/i18n-he.js", "api/routers/editorial.py",
    "editorial/conversation.py", "editorial/inbox.py", "editorial/status.py", "editorial/today.py",
]
QUOTED = re.compile(r"""(["'])(?:(?!\1).)*\1""")


def test_no_client_line_says_pc_worker():
    found = []
    for name in CLIENT_FILES:
        for n, line in enumerate((API / name).read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith(("#", "//", "*")):
                continue
            for m in QUOTED.finditer(line):
                if re.search(r"pc worker|reach the worker", m.group(0), re.I):
                    found.append(f"{name}:{n}: {m.group(0)[:80]}")
    assert not found, found

