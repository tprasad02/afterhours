"""Holds Claire's reply for a moment when the caller sounds like they haven't finished.

Waiting longer before every reply would make every call feel slow. So this waits only when the
words themselves are unfinished, such as "My number is" or half a phone number. If the caller
carries on, the reply is dropped before they hear it.
"""
import asyncio
import re
import time

import websockets

from call import digit_answers, digits_in, number_at_the_end

WAIT = 2.5  # seconds. In our real calls, pauses after unfinished words were under 2.
# Words that hardly ever end a sentence. A full stop means it did: "The light doesn't come on."
UNFINISHED = re.compile(r"\b(my|is|are|was|the|a|an|and|or|but|so|because|like|um+|uh+|er|well|actually|"
                        r"to|at|on|in|of|for|with|it's|i'm)[\s,…-]*$|(\.\.\.|…|,)\s*$", re.I)


def sounds_unfinished(heard):
    """Whether the caller's latest words need more after them. heard is all they have said."""
    if not heard:
        return False
    if UNFINISHED.search(heard[-1].replace("’", "'")):
        return True
    # Part of a phone number, but not "1 PM" or "apartment 3".
    pieces = digit_answers(heard)
    return len(digits_in(heard[-1])) >= 3 and number_at_the_end(pieces) is None


class ReplyHolder:
    """Passes Claire's words and voice on to the caller, now or a little later."""

    def __init__(self, dropped=lambda: None):
        self.dropped = dropped  # called when a reply is thrown away
        self.until = 0
        self.held = []
        self.timer = None

    def caller_said(self, call):
        """Decide how long to wait. In an emergency, never."""
        wait = call.alert_id is None and sounds_unfinished(call.heard)
        self.until = time.monotonic() + WAIT if wait else 0

    async def send(self, deliver, *arguments):
        """Run deliver(*arguments) once the wait is over, keeping everything in order."""
        left = self.until - time.monotonic()
        if left <= 0 and self.timer is None:
            return await deliver(*arguments)
        self.held.append((deliver, arguments))
        if self.timer is None:
            self.timer = asyncio.create_task(self.release(left))

    async def release(self, left):
        await asyncio.sleep(left)
        try:
            while self.held:  # more may arrive while these are sent
                deliver, arguments = self.held.pop(0)
                await deliver(*arguments)
        except websockets.ConnectionClosed:
            self.held = []  # they hung up
        self.timer = None

    def caller_carried_on(self):
        if self.held:
            self.dropped()
        self.close()

    def close(self):
        if self.timer:
            self.timer.cancel()
        self.timer, self.held, self.until = None, [], 0
