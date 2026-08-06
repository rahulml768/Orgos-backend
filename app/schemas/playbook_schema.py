from pydantic import BaseModel, Field


class SavePlaybookRequest(BaseModel):
    """Wording the founder approved, saved for reuse.

    `template` is whatever fields the action takes, with {{variables}} left where the text
    should change. It is passed through as given: which parts become variables is the
    founder's call, because guessing would mean guessing which name in the text is the
    recipient and which is the company - and getting that wrong bakes a stranger's name
    into every future send.
    """
    name: str = Field(min_length=1, max_length=120)
    provider: str
    action_name: str
    template: dict
    #: Only ever true because a person chose it. Never inferred, never suggested into.
    auto_send: bool = False


class AutoSendRequest(BaseModel):
    auto_send: bool
