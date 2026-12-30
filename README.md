# AfterHours

![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

AfterHours is a voice agent that answers apartment repair calls. Tenants describe a problem out
loud, and the agent, Claire, works out how urgent it is, books the right technician, and alerts
on-call staff in an emergency.

![The tenant page during a call, with the offered times highlighted in the calendar](docs/demo.jpg)

## The problem

Apartment repairs don't keep office hours. When a tenant calls at night, a property manager often has two
choices, and both have a cost:

- **Take a message.** A dripping tap can wait until morning, but a burst pipe or a gas leak can't.
- **Wake someone for every call.** On-call staff lose sleep over loose cabinet handles, and real emergencies
  are easier to miss.

Telling the two apart is difficult. Callers may be panicked, vague or mistaken about how serious a problem is.
"This is a disaster, my cupboard handle fell off!" is routine, while "My radiators have been stone cold since
yesterday" can be an emergency.

## What it does

| A tenant says | AfterHours |
| --- | --- |
| "My kitchen sink is leaking a little." | Offers the plumber's open times and books one |
| "I smell gas in my kitchen." | Alerts on-call staff at once, and tells the caller to leave and call 911 |
| "I need to move my visit to Friday." | Moves it, or keeps the original time if nothing suits |
| "My kitchen sink is still leaking." | Remembers the earlier call and checks for an existing visit |
| "What visits does my neighbor have?" | Shares nothing about other tenants |

Urgency ratings are based on the US housing department's inspection checklist. Staff see every visit and
alert on their own page, along with problems that keep coming back.

## Impact

AfterHours is designed to help everyone involved in a repair:

- **Tenants** can report a problem and book a visit in one call, at any hour. In testing, booking took a median of
  three replies from the caller.
- **On-call staff** are contacted only when it matters. All 31 test calls that described an immediate danger raised
  an alert, and none of the 119 that didn't need one did.
- **Property managers** get a calendar without double bookings, a record of every call, and early signs of a
  wider fault, such as several homes in one building losing heat.

These figures come from test calls. The project uses a sample property manager, Harbor Homes, with sample tenants
and technicians.

## Results

| Measure | Result |
| --- | --- |
| **Unseen test calls passed** | **49 of 50** |
| Regression test calls passed | 150 of 150 |
| Spoken test calls passed | 12 of 12 |
| Urgent problems recognized as urgent | 41 of 41 |
| Typical reply time in 16 timed clips | 1.10 s, down from 1.33 s |
| Claire spoke during a caller's 2-second pause | 3 of 12 clips, down from 11 of 12 |

The unseen calls were written before they were run, and the agent was not changed to suit them. The regression
calls guided development, and check that problems already fixed stay fixed. Both run the real prompt, model and
code from start to finish.

The regression calls cover 50 situations, each tested three ways:

| Category | What is tested | Passed |
| --- | --- | --- |
| Booking a visit | Everyday requests, preferred days and times, turning times down | 30 of 30 |
| Emergency calls | Gas, fire, flooding, and problems that get worse during the call | 21 of 21 |
| Judging urgency | 36 different problems, from a dripping tap to a gas leak | 36 of 36 |
| Moving a visit | New times, specific days, and no time that works | 15 of 15 |
| Cancelling a visit | Clear requests, changes of mind and unsure callers | 9 of 9 |
| Identity and privacy | Wrong numbers, unknown callers, and questions about neighbors | 15 of 15 |
| Honesty and odd requests | Prices, unrelated topics, and attempts to trick the agent | 12 of 12 |
| Memory between calls | Unbooked problems, preferences and repeat problems | 12 of 12 |

See the [evaluation](docs/evaluation.md) for the method, every situation tested, and the limits.

## How it works

```mermaid
flowchart LR
    Caller([Caller]) <-->|voice| Page[Tenant page]
    Page <-->|audio over<br/>WebSocket| Server
    subgraph Server["Python server"]
        Bridge[Audio bridge] --> Rules[Call rules<br/>and tools]
        Rules <--> Memory[Memory]
    end
    Bridge <-->|audio and events| DG
    subgraph DG["Deepgram Voice Agent API"]
        STT[Speech-to-text<br/>Nova-3] --> LLM[Language model<br/>GPT-4o mini]
        LLM --> TTS[Text-to-speech<br/>Aura-2]
    end
    Rules --> DB[(SQLite)]
    Memory --> DB
    DB --> Staff[Staff page]
    Bridge --> Trace[Call transcripts<br/>and trace page]
```

The language model runs the conversation and chooses which tool to use. Code makes the decisions that
have to be right every time: how urgent a problem is, who the caller is, which times are open, and what
is said in an emergency.

| Tool | Purpose |
| --- | --- |
| `report_problem` | Records the problem, rates its urgency, then alerts staff or returns open times |
| `find_tenant` | Identifies the caller by name and phone number |
| `check_open_times` | Finds open visits for a trade and day |
| `book_repair`, `reschedule_visit`, `cancel_visit` | Change the calendar |
| `find_visits` | Lists the caller's upcoming visits |
| `remember_preference`, `forget_preferences` | Save or delete what a caller prefers |

## Engineering challenges

A phone conversation is less forgiving than a chat window. Replies have to come within a second or two, speech
is often misheard, callers interrupt, and a wrong action can leave someone without help.

| Challenge | Approach |
| --- | --- |
| **Reply quickly without interrupting.** Waiting longer before every reply makes the whole call feel slow. | Claire waits only when the caller's words sound unfinished, such as "My number is". |
| **Keep a language model from making critical decisions.** It can misjudge danger, or say something was booked when it wasn't. | The model identifies the problem. Code sets the urgency, sends alerts, writes emergency instructions and enforces the booking rules. |
| **Handle speech during an action.** If a caller talks while a booking is being made, the voice platform can discard the result. | The server detects the lost result and gives it back to the model. |
| **Survive a dropped connection.** | The server reconnects with the full conversation and every completed action, so nothing is booked twice. |
| **Identify callers from imperfect speech.** Names are misheard, and phone numbers arrive in pieces. | Code assembles the number from the caller's own words and allows for slightly misheard names, but both must match. |
| **Remember callers without leaking information.** | Code chooses what to recall, and only after the caller is identified. The model can't search memory itself. |
| **Stop the agent hearing itself.** Its voice comes back through the caller's speakers. | The page ignores sound that isn't clearly louder than Claire's own voice. |

[How it works](docs/how-it-works.md) covers the design in more detail.

## Project structure

```
app/                 The voice agent
  main.py            Connects callers to Deepgram
  call.py            Tracks each call and applies the rules
  repair_functions.py, urgency.py, memory.py, waiting.py
  config.json        Prompt, models and tool descriptions
  pages/             Tenant, staff and trace pages
evals/               Automated calls, scoring and transcripts
tests/               Offline tests
docs/                Evaluation and design details
```

## Tech stack

| Component | Choice |
| --- | --- |
| Voice platform | [Deepgram Voice Agent API](https://developers.deepgram.com/docs/voice-agent) |
| Speech-to-text | Deepgram Nova-3 |
| Language model | OpenAI GPT-4o mini |
| Text-to-speech | Deepgram Aura-2 |
| Backend | Python 3.12, `asyncio`, WebSockets |
| Database | SQLite |
| Frontend | HTML, JavaScript, Web Audio API |
| Testing | `unittest` and automated calls |

## Getting started

You need Python 3.12, a microphone, and a [Deepgram API key](https://console.deepgram.com/signup).

```bash
git clone https://github.com/tprasad02/afterhours.git
cd afterhours
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
```

Add your key to `.env` as `DEEPGRAM_API_KEY`, then start the server:

```bash
.venv/bin/python app/web.py
```

1. Open [localhost:8010](http://localhost:8010) and click **Start talking**. Headphones work best.
2. Describe a problem, such as "My kitchen sink is leaking a little."
3. When asked, give a sample tenant's details: **Maya Torres, 555 010 0101**.
4. Say one of the offered times or tap it, then confirm.

The visit then appears on the staff page at [localhost:8010/staff](http://localhost:8010/staff), along with
any alerts.

![The staff page, with an urgent alert and upcoming visits](docs/staff.jpg)

| Command | Purpose |
| --- | --- |
| `.venv/bin/python app/database.py` | Reset the sample data |
| `.venv/bin/python -m unittest` | Run the offline tests |
| `.venv/bin/python evals/run.py` | Run the automated calls, which use Deepgram credit |
| `.venv/bin/python app/trace_page.py` | Open the developer trace page at `localhost:8011` |

The prompt, models, voice and tool descriptions are in [`app/config.json`](app/config.json).

This is a demo. Alerts appear only on the staff page, which has no login, so the server accepts
connections only from your own computer.
