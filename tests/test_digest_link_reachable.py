"""Links that only work on the machine that sent them.

`FRONTEND_URL` falls back to `http://localhost:3000` when it is not configured. That is
right for a developer and invisible in a deployment that forgot to set it: the digest still
sends, still looks complete, and carries a "Continue this:" link that only its own server
can open.

Measured - a delivered digest carried `http://localhost:3000/chat/d2a1e061-...`.

Worse than a broken link, because a broken link is reported. This one looks like the way in
right up until it is tapped, and the founder concludes the product is broken rather than
that one setting is missing.
"""

from __future__ import annotations

import pytest

from app.services.social.digest_delivery import reachable


@pytest.mark.parametrize("url", [
    "http://localhost:3000",
    "http://localhost:3000/chat/abc",
    "https://127.0.0.1:8080",
    "http://0.0.0.0:3000",
    "http://host.docker.internal:3000",
    "http://mymac.local",
])
def test_a_link_only_this_machine_can_open_is_refused(url):
    assert reachable(url) is False


@pytest.mark.parametrize("url", [
    "https://app.agentra.live",
    "https://app.agentra.live/chat/abc",
    "http://staging.example.co.uk",
])
def test_a_real_address_is_allowed(url):
    assert reachable(url) is True


@pytest.mark.parametrize("url", ["", "   ", None, "not a url", "/chat/abc", "chat/abc"])
def test_nothing_and_nonsense_are_refused(url):
    """A URL we cannot read the host out of is one we cannot vouch for."""
    assert reachable(url) is False


def test_the_check_runs_before_the_link_is_appended():
    """The guard has to sit on the append, not on the send: by the time a channel formats
    the body the link is already inside it."""
    import inspect

    from app.services.social import digest_delivery

    src = inspect.getsource(digest_delivery.deliver)
    assert "reachable(FRONTEND_URL)" in src
    assert src.index("reachable(FRONTEND_URL)") < src.index("Continue this:")


def test_a_refused_link_is_loud_rather_than_silent():
    """The setting is missing, not the feature. A debug line would leave a deployment
    mailing linkless digests forever with nothing saying why."""
    import inspect

    from app.services.social import digest_delivery

    src = inspect.getsource(digest_delivery.deliver)
    assert "log.warning" in src
    assert "Set it to the real app URL" in src
