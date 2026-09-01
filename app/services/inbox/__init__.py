"""Mail coming IN - what arrived, what it means, and who is still waiting.

The pipeline in order: sync it, filter the machines out of it, judge what a human actually
wrote, extract what it commits us to, and notice who has been waiting for a reply.

Its recurring hazard is the opposite of most: this half of the system READS a live mailbox
with real clients in it, so the expensive mistake is not missing something, it is acting -
a draft that sends itself, a reply to a newsletter, an answer to a thread nobody asked us
to answer. Almost everything here decides NOT to act.
"""
