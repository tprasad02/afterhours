# AfterHours

![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

AfterHours is a voice agent that answers apartment repair calls. Tenants describe a problem out
loud, and the agent, Claire, works out how urgent it is, books the right technician, and alerts
on-call staff in an emergency.

Outside office hours, a burst pipe needs someone now and a dripping tap can wait for a visit.
AfterHours handles both in one conversation, so staff are only woken for real emergencies.

![The tenant page during a call, with the offered times highlighted in the calendar](docs/demo.jpg)

- **Booking:** books, moves and cancels visits on a live calendar, without double-booking
- **Urgency:** rates each problem using the US housing department's inspection checklist
- **Memory:** recognizes returning callers, unfinished requests and repeat problems
- **Privacy:** shares visit details only after a caller's name and phone number both match
- **Natural conversation:** handles interruptions, pauses and changes of mind

The project is set up for a sample property manager, Harbor Homes, with sample tenants and technicians.

## Results

| Measure | Result |
| --- | --- |
| Automated test calls passed | 150 of 150 |
| Spoken test calls passed | 12 of 12 |
| Urgent problems recognized as urgent | 41 of 41 |
| Typical time from the caller finishing to Claire speaking | 1.10 s, down from 1.33 s |
| Claire spoke during a caller's 2-second pause | 3 of 12 clips, down from 11 of 12 |

The automated calls run the real prompt, model and code from start to finish. They cover 50 situations,
each tested three ways:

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

### Engineering challenges

- **Replying quickly without interrupting.** Waiting longer before every reply makes the whole call feel
  slow. Claire waits only when the caller's words sound unfinished, such as "My number is".
- **Actions interrupted by speech.** If a caller talks while a booking is being made, the voice platform
  can discard the result. The server detects this and gives the result back to the model.
- **Dropped connections.** The server reconnects with the full conversation and every completed action,
  so the call continues and nothing is booked twice.
- **Claims that don't match reality.** Code tells the model what has been booked or sent, and the tests
  compare what Claire says with the calendar and alerts.
- **Memory without leaks.** Code chooses what to recall, and only after the caller is identified. The
  model can't search memory itself.

[How it works](docs/how-it-works.md) covers the design in more detail.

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
.venv/bin/python web.py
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
| `.venv/bin/python database.py` | Reset the sample data |
| `.venv/bin/python -m unittest` | Run the offline tests |
| `.venv/bin/python evals/run.py` | Run the automated calls, which use Deepgram credit |
| `.venv/bin/python trace_page.py` | Open the developer trace page at `localhost:8011` |

The prompt, models, voice and tool descriptions are in [`config.json`](config.json).

This is a demo. Alerts appear only on the staff page, which has no login, so the server accepts
connections only from your own computer.
