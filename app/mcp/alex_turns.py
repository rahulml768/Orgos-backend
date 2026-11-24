"""Alex turns started from an MCP client, run in the background and collected later.

A turn that delegates to a department takes one to three minutes - longer than an
assistant will hold a tool call open. So `ask_alex` starts the turn, waits a bounded
time, and hands back a turn id when the work is still going; `check_alex_turn` waits on
the same turn. The turn itself runs exactly as it does from the app: the same chat
service, the same thread guard, the same requester scope, and it is saved to the same
conversation, so the founder can open it in Agentra at any point.

Turns are held in this process. A restart loses the handle, not the work: the turn's
messages are already in the conversation, which the result links to.

This assumes ONE backend process, which is how deploy/ecosystem.config.cjs runs uvicorn
(no --workers). With several workers, check_alex_turn can land on a process that never saw
the turn; moving turns to a shared store comes before adding workers.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from app.core.logger import get_logger
from app.mcp.workspace import Principal

log = get_logger(__name__)

#: Bound on how long one tool call waits before returning "still working".
WAIT_SECONDS = 45.0
#: A finished turn's result is kept this long for a late check_alex_turn.
KEEP_SECONDS = 2 * 60 * 60
#: Running turns one person may have at once. Each is a full agent run.
MAX_RUNNING_PER_PERSON = 3
#: Turns one person may start in an hour. An assistant stuck in a loop calls ask_alex
#: again and again, and each call is a full agent run billed to the company.
MAX_STARTED_PER_HOUR = 40


class TurnLimit(Exception):
    pass


@dataclass
class Turn:
    id: str
    user_id: str
    company_id: str
    message: str
    started_at: str
    session_id: str | None = None
    reply: list[str] = field(default_factory=list)
    error: str | None = None
    done: asyncio.Event = field(default_factory=asyncio.Event)
    started_monotonic: float = field(default_factory=time.monotonic)
    finished_monotonic: float | None = None
    task: asyncio.Task | None = None

    @property
    def text(self) -> str:
        return "".join(self.reply).strip()


class AlexTurns:
    def __init__(self):
        self._turns: dict[str, Turn] = {}

    def _prune(self) -> None:
        now = time.monotonic()
        for tid in [t.id for t in self._turns.values()
                    if t.finished_monotonic and now - t.finished_monotonic > KEEP_SECONDS]:
            self._turns.pop(tid, None)

    def get(self, turn_id: str, p: Principal) -> Turn | None:
        """Only the person who started a turn can read it; anyone else gets None."""
        self._prune()
        t = self._turns.get(turn_id)
        if not t or t.user_id != p.user_id or t.company_id != p.company_id:
            return None
        return t

    def start(self, p: Principal, message: str, session_id: str | None, requester: dict | None) -> Turn:
        self._prune()
        running = sum(1 for t in self._turns.values() if t.user_id == p.user_id and not t.done.is_set())
        if running >= MAX_RUNNING_PER_PERSON:
            raise TurnLimit(f"You already have {running} requests with Alex in progress. "
                            "Check on one with check_alex_turn before starting another.")
        hour_ago = time.monotonic() - 3600
        started = sum(1 for t in self._turns.values()
                      if t.user_id == p.user_id and t.started_monotonic >= hour_ago)
        if started >= MAX_STARTED_PER_HOUR:
            raise TurnLimit(f"That is {started} requests to Alex in the last hour from this "
                            "connector, which is the limit. Continue in the Agentra app, or try "
                            "again later.")
        turn = Turn(id=uuid4().hex, user_id=p.user_id, company_id=p.company_id, message=message,
                    started_at=datetime.now(timezone.utc).isoformat(), session_id=session_id)
        self._turns[turn.id] = turn
        # Not tied to the MCP request: the turn must outlive the call that started it.
        turn.task = asyncio.get_running_loop().create_task(self._run(turn, p, requester))
        return turn

    async def _run(self, turn: Turn, p: Principal, requester: dict | None) -> None:
        from app.core.container import container

        try:
            async for event in container.chat.send_message_stream(
                company_id=p.company_id,
                company=p.company,
                user_message=turn.message,
                session_id=turn.session_id,
                requester=requester,
            ):
                if not isinstance(event, dict):
                    continue
                kind = event.get("type")
                if kind == "session" and event.get("session_id"):
                    turn.session_id = str(event["session_id"])
                elif kind == "token":
                    turn.reply.append(str(event.get("content") or ""))
                elif kind == "error":
                    turn.error = str(event.get("message") or "Alex could not finish this request.")
        except Exception as e:  # noqa: BLE001 - the error is the result the caller reads
            log.error(f"mcp: alex turn {turn.id} failed: {e}")
            turn.error = "Alex hit an error before finishing. Open the conversation in Agentra to see where it stopped."
        finally:
            turn.finished_monotonic = time.monotonic()
            turn.done.set()

    @staticmethod
    async def wait(turn: Turn, seconds: float = WAIT_SECONDS, on_tick=None) -> bool:
        """True when the turn finished within `seconds`. `on_tick` is awaited every few
        seconds with the elapsed time, so a client that shows progress has something to show."""
        deadline = time.monotonic() + seconds
        while not turn.done.is_set():
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            try:
                await asyncio.wait_for(turn.done.wait(), timeout=min(5.0, left))
            except (asyncio.TimeoutError, TimeoutError):
                if on_tick:
                    try:
                        await on_tick(seconds - max(0.0, deadline - time.monotonic()))
                    except Exception:  # noqa: BLE001 - progress is best-effort
                        pass
        return True


turns = AlexTurns()
