from app.services.outreach.bounce_watch import bounced_addresses, is_system_notice

SENT = {"info@wonderful.ai", "hello@surfe.com"}


def test_a_permanent_failure_naming_an_address_we_sent_to_is_a_bounce():
    text = ("Address not found Your message wasn't delivered to info@wonderful.ai because the "
            "address couldn't be found. The response was: 550 5.1.1 The email account does not exist")
    assert bounced_addresses(text, SENT) == ["info@wonderful.ai"]


def test_a_temporary_failure_is_left_alone():
    text = "Message to hello@surfe.com delayed: 451 4.4.1 will retry for 48 hours"
    assert bounced_addresses(text, SENT) == []


def test_a_notice_about_an_address_we_never_wrote_to_is_not_ours():
    assert bounced_addresses("550 5.1.1 unknown@elsewhere.com does not exist", SENT) == []


def test_only_the_mail_systems_own_senders_are_read_as_notices():
    assert is_system_notice("mailer-daemon@googlemail.com")
    assert is_system_notice("Postmaster@example.com")
    assert not is_system_notice("alert@uptimerobot.com")
    assert not is_system_notice("david@surfe.com")
