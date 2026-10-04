"""When the model writes a tool call as prose instead of calling it.

Reported from the running product, on Cerebras (gpt-oss-120b). Asked to email a business
partner, Alex replied with this, verbatim, on screen:

    We need to suggest connecting Gmail tool.{
    "provider": "gmail",
    "reason": "to send the urgent meeting email",
    "_why": "need Gmail connection to send the email"
    }I'm ready to fire off the meeting note, but we need Gmail connected first.

Two failures in one message. The Connect card never appeared, because nothing recognised
that as a call - every other salvage in `tool_parse` finds the FUNCTION NAME in the markup,
and here the name was in the English sentence and the arguments were a bare object beside
it. And the raw JSON went out to the founder, which is the machine's internals arriving
where an email was asked for.

The argument signature is what makes this recoverable: a tool's required parameters are a
fingerprint, and an object whose keys are exactly {provider, reason} is not something a
person types. The tests below guard both directions - recovering the call, and leaving
alone the JSON someone actually asked for.
"""

from app.agents.tool_parse import parse_embedded_tool_calls, strip_embedded_tool_markup

LEAKED = (
    'We need to suggest connecting Gmail tool.{\n\n'
    '"provider": "gmail",\n\n'
    '"reason": "to send the urgent meeting email",\n\n'
    '"_why": "need Gmail connection to send the email"\n\n'
    "}I'm ready to fire off the meeting note, but we need Gmail connected first."
)


def test_the_call_is_recovered_so_the_connect_card_appears():
    calls = parse_embedded_tool_calls(LEAKED)
    assert calls == [("suggest_connect_tool",
                      {"provider": "gmail",
                       "reason": "to send the urgent meeting email"})]


def test_the_models_own_commentary_is_not_passed_to_the_tool():
    """`_why` is in no schema. Forwarding it fails the handler that receives it."""
    _, args = parse_embedded_tool_calls(LEAKED)[0]
    assert "_why" not in args


def test_the_founder_never_sees_the_json():
    shown = strip_embedded_tool_markup(LEAKED)
    assert "{" not in shown and "provider" not in shown
    assert "fire off the meeting note" in shown


def test_the_self_instruction_goes_too():
    """"We need to suggest connecting Gmail tool" is the model talking to itself."""
    assert "suggest connecting" not in strip_embedded_tool_markup(LEAKED).lower()


def test_json_the_founder_asked_for_survives():
    """The mirror-image bug: answering "give me that as JSON" with an empty code block."""
    text = 'Here it is:\n```json\n{"provider": "gmail", "reason": "x"}\n```'
    shown = strip_embedded_tool_markup(text)
    assert '"provider": "gmail"' in shown


def test_fenced_json_is_not_executed_either():
    """A code sample is something to read, not a call to make."""
    text = 'Example:\n```json\n{"provider": "gmail", "reason": "x"}\n```'
    assert parse_embedded_tool_calls(text) == []


def test_an_ordinary_sentence_is_untouched():
    text = "Your meeting is at 12 pm tomorrow at Sindhi Sweets, Sector 17."
    assert strip_embedded_tool_markup(text).strip() == text


def test_an_unrecognised_object_is_hidden_but_not_executed():
    """Stripping is wider than recovery on purpose: an object we cannot attribute is
    still machine output, and no reader wants it - but we must not guess a call from it."""
    text = 'Working on it.{"foo": 1, "bar": 2}Done.'
    assert parse_embedded_tool_calls(text) == []
    assert "foo" not in strip_embedded_tool_markup(text)


def test_the_established_shapes_still_win():
    """A named call must keep taking precedence - this new shape is the last resort."""
    calls = parse_embedded_tool_calls('(check_integration){"provider": "slack"}')
    assert calls == [("check_integration", {"provider": "slack"})]


# ── matched against the tools the agent actually has ─────────────────────────
#
# The fixed signature list was written one leak at a time, so the next leak was always a
# tool it did not list. Live, after the founder answered a Sales request, Alex wrote
# resolve's arguments as text - {"kind": "department_request", "id": ..., "note": ...} -
# and the answer was printed instead of recorded.

def _tool(name, required, props):
    return {"type": "function", "function": {"name": name, "parameters": {
        "type": "object", "required": required, "properties": props}}}


TOOLS = [
    _tool("resolve", ["kind"], {"kind": {"type": "string", "enum": ["commitment", "department_request"]},
                                "id": {"type": "string"}, "note": {"type": "string"},
                                "outcome": {"type": "string"}, "_why": {"type": "string"}}),
    _tool("delegate_to_specialist", ["department", "role", "task"],
          {"department": {}, "role": {}, "task": {}, "_why": {}}),
    _tool("create_task", ["title"], {"title": {}, "note": {}}),
]
ANSWER = '{"kind":"department_request","id":"9428787d","note":"40% no; max 15% if signed this month"}'


def test_arguments_that_fit_one_of_the_agents_tools_are_that_call():
    assert parse_embedded_tool_calls(ANSWER, TOOLS) == [(
        "resolve", {"kind": "department_request", "id": "9428787d",
                    "note": "40% no; max 15% if signed this month"})]
    assert strip_embedded_tool_markup(ANSWER + "Done.") == "Done."


def test_an_envelope_naming_a_tool_is_that_call_once():
    text = ('{"tool":"delegate_to_specialist","args":{"department":"Sales","role":"sdr",'
            '"task":"Find 10 leads"}}')
    assert parse_embedded_tool_calls(text, TOOLS) == [
        ("delegate_to_specialist", {"department": "Sales", "role": "sdr", "task": "Find 10 leads"})]


def test_what_fits_no_tool_or_more_than_one_is_not_run():
    # an enum value the tool does not allow
    assert parse_embedded_tool_calls('{"kind":"payment","id":"x"}', TOOLS) == []
    # a key no tool takes
    assert parse_embedded_tool_calls('{"kind":"commitment","colour":"red"}', TOOLS) == []
    # a lone key fits too many things to be sure of
    assert parse_embedded_tool_calls('{"title":"Q4"}', TOOLS) == []
    # an envelope naming a tool the agent does not have
    assert parse_embedded_tool_calls('{"tool":"wire_money","args":{"to":"x"}}', TOOLS) == []
    # two tools fit
    both = TOOLS + [_tool("annotate", ["note"], {"note": {}, "title": {}})]
    assert parse_embedded_tool_calls('{"title":"Q4","note":"n"}', both) == []


def test_without_the_agents_tools_only_the_known_signatures_are_run():
    assert parse_embedded_tool_calls(ANSWER) == []
