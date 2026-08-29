"""What a tool result looks like to the MODEL, as opposed to what the system keeps.

A tool result carries two audiences at once. The system needs where a file physically is,
so it can serve it; the model needs to know a file exists and what it is called. Handing
the model the first has one predictable consequence - it writes it down.

Measured: asked in chat what last month's ad spend was, the answer came back with a table
of storage/research/1a3ec55b-5064-.../google-ads-live-insights.html in it. The founder can
do nothing with that. It is not a link they can open, it means nothing to them, and it
buries the one line they actually asked for.

Telling the model not to print paths was already tried, in more than one prompt. It is the
wrong shape of fix: an instruction competing with a value sitting right there in the data.
Not showing it is the fix, and the system keeps the real result either way.
"""

from __future__ import annotations

import json
import re

#: A quoted JSON string that holds a filesystem location. Matches the project's storage
#: tree and ordinary absolute paths, on either platform's separator.
_PATH_IN_JSON = re.compile(
    r'"((?:[A-Za-z]:)?[^"]*?(?:storage[/\\]|[/\\]var[/\\]|[/\\]tmp[/\\])[^"]*)"'
)


def _basename(path: str) -> str:
    return re.split(r"[/\\]", path)[-1] or path


def for_model(result, limit: int = 4000) -> str:
    """Serialise a tool result for the model, with locations reduced to file names.

    Never raises: a result that will not serialise is still worth showing as text, and a
    formatting failure must not take down the tool call that succeeded.
    """
    try:
        blob = json.dumps(result, default=str)
    except Exception:
        blob = str(result)
    blob = _PATH_IN_JSON.sub(lambda m: '"' + _basename(m.group(1)) + '"', blob)
    return blob[:limit] if limit else blob
