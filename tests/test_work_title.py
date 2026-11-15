from app.agents.ceo.delegation import work_title


def test_a_long_request_is_cut_at_a_word_after_its_first_sentence():
    t = work_title("Marketing", "Compile a competitor research brief focusing on the top performance-shoe brands and their messaging pillars across every channel. Then more.")
    assert t.startswith("[Marketing] Compile a competitor research brief")
    assert t.endswith("…") and not t.endswith("pillar…") and len(t) < 110


def test_a_short_request_is_kept_whole():
    assert work_title("Sales", "Draft a reply to Acme. Check pricing first.") == "[Sales] Draft a reply to Acme."
    assert work_title("Sales", "Follow up with Acme") == "[Sales] Follow up with Acme"
