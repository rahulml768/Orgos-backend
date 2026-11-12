"""A specialist that is one slice of a bigger specialist's job.

The Marketing team splits a wide role (SEO, long-form and conversion copy) into narrower people
without copying anything: the narrow class inherits the wide one's tools, rules and habits, and
this mixin only narrows which of its tools it can reach, who it says it is, and what it does
when asked for something that is not its slice. A fix to the shared machinery reaches every
slice; there is no second implementation to drift.

Used as `class Tess(ScopedTools, SeoSpecialist)` - the mixin first, so its overrides win.
"""

from __future__ import annotations


class ScopedTools:
    LABEL = ""          # what they are called: "Technical SEO Specialist"
    REMIT = ""          # one or two sentences: what they own
    NOT_YOURS = ""      # whose the rest is, said to the model so it can pass the work on
    TOOLS: frozenset = frozenset()

    def _specialty_brief(self) -> str:
        return (
            f"You are the {self.LABEL}. {self.REMIT}\n"
            f"YOUR SLICE IS {self.LABEL.upper()}, AND ONLY IT. {self.NOT_YOURS} Say whose it "
            "is and stop, rather than doing it \"while you are here\".\n\n"
            + super()._specialty_brief())

    def _extra_tools(self) -> list:
        return [t for t in super()._extra_tools()
                if t.get("function", {}).get("name") in self.TOOLS]

    def _scope_always(self) -> tuple:
        # A handful of tools is the whole job, so none of it is scoped away. Gia, asked how to be
        # recommended by ChatGPT, was given RESEARCH only - none of her five GEO tools - and
        # wrote a plan from nothing, with owners the team does not have.
        return tuple(super()._scope_always()) + tuple(sorted(self.TOOLS))

    def _capability_families(self) -> dict:
        kept = {}
        for name, (about, tools) in super()._capability_families().items():
            mine = tuple(t for t in tools if t in self.TOOLS)
            if mine:
                kept[name] = (about, mine)
        return kept

    def _execute_extra(self, name: str, args: dict):
        if name not in self.TOOLS:
            return (
                {"success": False,
                 "error": (f"{name} is not {self.LABEL} work. {self.NOT_YOURS} Say whose it "
                           "is and stop.")},
                {"type": "error", "tool": name, "agent": self.ROLE})
        return super()._execute_extra(name, args)
