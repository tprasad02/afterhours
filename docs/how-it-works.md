# How it works

[Back to the README](../README.md)

## Audio and events

The browser sends microphone audio to the Python server over a WebSocket, and the server passes it to
Deepgram. Deepgram returns speech to play and events to act on, such as a request to use a tool. Each call
has separate tasks for receiving audio, sending it, and handling what comes back.

- **Interruptions:** when the caller starts talking, the page drops any speech it hasn't played yet.
- **Unfinished sentences:** after words like "My number is", or part of a phone number, a reply is held for
  up to 2.5 seconds. If the caller carries on, it is discarded. Replies in an emergency are never held.
- **Speaker echo:** while Claire speaks, the page ignores sound that isn't clearly louder than her own voice.
- **Dropped connections:** if Deepgram reports an error, or doesn't confirm an action within 4 seconds, the
  server opens a new connection with the conversation so far.
- **Tapping a time:** a tapped time is sent as if the caller had said it, so it follows the same rules.

## Urgency

The model identifies the kind of problem. [`urgency.py`](../app/urgency.py) then looks up its rating, so the same
kind of problem always gets the same response. Ratings are based on HUD's
[inspection checklist](https://www.hud.gov/sites/dfiles/PIH/documents/NSPIRE-HCV-Checklist.pdf).

| HUD rating | Rating here | Response | Examples |
| --- | --- | --- | --- |
| Life-Threatening | Immediate emergency | Alerts on-call staff at once | Gas leak, exposed wires, no heat in winter |
| Severe | Emergency | Offers a visit, and alerts staff if nothing is open within 24 hours | No hot water, front door won't lock |
| Moderate or Low | Non-emergency | Books a normal visit | Dripping tap, broken fridge |

The responses are Harbor Homes' own policy, as are the ratings for some problems that HUD rates lower or doesn't
list: fire, flooding, falling ceilings, scalding water and steam leaks are immediate emergencies, and losing all
power or water is an emergency.

## Rules enforced in code

- A slot can hold only one active booking, and past or unknown slots are refused.
- Moving a visit is a single step, so a failed move keeps the original time.
- Viewing or changing a visit requires a matching name and phone number, and callers can reach only their own.
- A visit is cancelled only if the caller asked for or agreed to it. Turning down new times isn't enough.
- Falling ceilings, scalding water and steam leaks are also detected from the caller's own words.
- Emergency instructions use fixed wording, and never promise that help is on its way.
- Weekdays are converted to dates in code.

## Memory

Claire remembers a caller's problems, visits and preferences for up to 180 days.

| Remembered | How it is used |
| --- | --- |
| Earlier problems | "I remember you called about your kitchen sink on Tuesday, and we didn't book a visit." |
| Existing visits | Checks whether it is the same problem before booking another visit |
| Unbooked problems | Asks once whether they still need fixing |
| Preferences | "You told me mornings are best, so how about Wednesday at 8 AM?" |
| Repeat problems | Flags a third report of the same problem to staff |
| Building patterns | Shows staff when several homes report the same kind of problem within a week |

- Nothing is recalled until the caller is identified, and never about another tenant.
- Memory never affects urgency, and isn't mentioned in an emergency.
- What a caller asks for now takes priority over a saved preference.
- Codes, card details and long numbers are not saved as notes.
- Callers can ask what is remembered and have their preferences deleted.

## Tenant and staff pages

The server decides what each page receives. The tenant page shows open times and, once the caller is
identified, their own visits. Other tenants' visits appear only as "Unavailable". The staff page shows
alerts, all upcoming visits, and repeat problems.

## Trace page

![The trace page, showing one call step by step](trace.jpg)

The trace page shows each call step by step: what was heard, which tools ran and what they returned, which
memories and rules were used, and how long each reply took. It runs as a separate program for developers.

Transcripts are saved in [`evals/calls`](../evals/calls). They contain everything the caller says, but no audio.

## Code

| File | Purpose |
| --- | --- |
| [`main.py`](../app/main.py) | Connects the caller to Deepgram, and reconnects if needed |
| [`call.py`](../app/call.py) | Tracks one call and applies the rules |
| [`repair_functions.py`](../app/repair_functions.py) | The tools |
| [`urgency.py`](../app/urgency.py) | Urgency ratings |
| [`memory.py`](../app/memory.py) | Memory between calls |
| [`waiting.py`](../app/waiting.py) | Holds replies when the caller hasn't finished |
| [`database.py`](../app/database.py) | Tables and sample data |
| [`web.py`](../app/web.py) | Serves the tenant and staff pages |
| [`call_log.py`](../app/call_log.py), [`trace_page.py`](../app/trace_page.py) | Transcripts and the trace page |
| [`evals/`](../evals) | Automated calls, scoring and transcripts |
