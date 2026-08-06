from pydantic import BaseModel, Field


class AnswerQuestionRequest(BaseModel):
    """The founder answering, in the app, something Alex asked on Slack or WhatsApp.

    `answer` is their words, not a summary of them - it is fed back to Alex to be turned
    into commitments and tasks, and a paraphrase is where invented detail creeps in.
    """
    answer: str = Field(min_length=1, max_length=4000)
