# AfterHours

![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

**The repair line that never closes.** AfterHours answers maintenance calls for property
managers. Tenants say what's wrong in their own words, and it works out how urgent the
problem is, books the right technician, and alerts the on-call person when it can't wait.

> A pipe that bursts at 2am doesn't wait for the office to open. If nobody picks up,
> the tenant is stuck and the damage gets worse. If everything goes to the on-call
> person, they get woken up for dripping taps. AfterHours **tells those two calls apart
> and acts on each one**.

- **Books real openings.** Offers times from the technicians' calendar and never double-books.
- **Moves and cancels visits.** Tenants can change their plans in the same call.
- **Escalates emergencies.** Raises an alert for the on-call person with the tenant's details.
- **Shows as it talks.** Open times light up on the tenant's screen as she offers them, and they can say one or tap it.
- **Keeps tenants private.** Callers see only their own visits, and only once identified. Staff see everything.
- **Sounds natural.** Tenants can interrupt, pause, or change their mind.
- **Keeps a record.** Every call is saved with what was said and what was done.

It comes set up for a sample property manager, Harbor Homes, with sample tenants and
technicians, so you can try it straight away. The agent answers as Claire. She doesn't open
by saying she's an AI, but always says so if asked.

![The tenant page: Sam asks for Thursday and Claire's offered times light up in the calendar](docs/demo.jpg)

## Set it up

You need Python 3.12, a microphone, and a [Deepgram](https://console.deepgram.com/signup)
API key.

1. Download the project and open its folder:

   ```bash
   git clone https://github.com/tprasad02/afterhours.git
   cd afterhours
   ```

2. Install what it needs:

   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

3. Create your settings file, then open `.env` and paste your key after `DEEPGRAM_API_KEY=`:

   ```bash
   cp .env.example .env
   ```

4. Start it:

   ```bash
   .venv/bin/python web.py
   ```

5. Open **http://localhost:8010**, the tenant page. The staff page is at **http://localhost:8010/staff**.

## Book your first visit

1. Click **Start talking** and allow the microphone. Headphones give the best results.
2. Wait for Claire to say hello, then describe the problem: *"My kitchen sink is leaking a little."*
3. When she asks who you are, say **"Maya Torres, 555 010 0101"**. Maya is a sample tenant. The
   name and number must match. Her visits now appear on the page.
4. Claire offers the earliest times, which light up in the calendar. Say one, tap any open
   time, or ask for a day: *"Do you have anything on Friday?"*
5. Say **yes** to confirm. Tapping a time counts as a yes.
6. It shows as **Your visit** in the calendar. Click **Hang up** when you're done, and see the
   same visit on the staff page.

**To change a visit,** start another call and say *"I need to move my visit"* or *"I need to
cancel my visit"*, then give the same name and number.

**In an emergency,** say what's happening, such as *"Water is pouring through my ceiling!"*
Alerts appear on the staff page. They are not sent to a real person, so never rely on this for an
actual emergency: call 911.

| Command | What it does |
| --- | --- |
| `.venv/bin/python web.py` | Start the repair line in your browser |
| `.venv/bin/python database.py` | Reset the calendar to fresh sample data |
| `.venv/bin/python -m unittest` | Check the code (77 checks, offline) |
| `.venv/bin/python evals/run.py` | Run the 138 automatic test calls, using some Deepgram credit |

The other sample tenants are at the top of [`database.py`](database.py).

## Two pages

| | Tenant page, `/` | Staff page, `/staff` |
| --- | --- | --- |
| Before the caller is identified | Open times only | Everything |
| After | Their own visits as well | Everything |
| Other tenants | Shown only as "Unavailable" | Name, number, address and problem |
| Alerts | Not shown | Shown, updating live |

![The staff page, with an urgent alert and every upcoming visit](docs/staff.jpg)

The server decides what each page receives, so other tenants' details never reach the tenant
page at all. **The staff page has no login yet.** The server only accepts connections from
your own computer, so add a login before putting it online.

## Phone line (optional)

Calls can also come in on a real number through LiveKit. Its
[free plan](https://docs.livekit.io/deploy/admin/quotas-and-limits/) includes one US number
and 50 incoming minutes, and calls stop at that limit instead of being charged. This route
has not been tried on a real call yet.

1. Create a LiveKit Cloud project and put its `LIVEKIT_URL`, `LIVEKIT_API_KEY` and
   `LIVEKIT_API_SECRET` in `.env`.
2. In the dashboard, open **Telephony**, then **Phone Numbers**, and rent the free local number.
3. Create a dispatch rule of type **Individual** with the agent name `harbor-homes`, and
   assign the number to it.
4. Install and start, then call the number:

```bash
.venv/bin/pip install -r requirements-phone.txt
.venv/bin/python phone.py start
```

The number is only answered while `phone.py` is running.

## Configuration

| Setting | Where | Default |
| --- | --- | --- |
| `DEEPGRAM_API_KEY` | `.env` | None, required |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | `.env` | None, only for phone calls |
| Speech-to-text model | `config.json`, `agent.listen` | `nova-3` |
| Language model and temperature | `config.json`, `agent.think.provider` | `gpt-4o-mini`, 0.3 |
| Prompt | `config.json`, `agent.think.prompt` | Harbor Homes; `{now}` becomes the current date and time on each call |
| Tool descriptions | `config.json`, `agent.think.functions` | The seven tools below |
| Voice | `config.json`, `agent.speak` | `aura-2-thalia-en` |
| Greeting and name | `config.json`, `agent.greeting` and the start of the prompt | Claire, from Harbor Homes repairs |
| Web page port | `PORT` in `web.py` | 8010 |
| Visit times, days ahead, sample data | Top of `database.py` | Weekdays at 8, 10, 1 and 3, two weeks ahead |

Deepgram connects to the language model itself, so no separate key is needed for it.

## Tech stack

| Component | Choice |
| --- | --- |
| Voice platform (commercial) | [Deepgram Voice Agent API](https://developers.deepgram.com/docs/voice-agent), which also handles turn-taking |
| Voice platform (open source) | [LiveKit Agents](https://github.com/livekit/agents), for phone calls only |
| Core framework | Python 3.12 with `asyncio`. The agent flow is plain Python and the prompt, with no agent framework |
| Telephony | LiveKit Phone Numbers (optional, not yet tried on a real call) |
| Speech-to-text | Deepgram Nova-3 |
| LLM | OpenAI `gpt-4o-mini`, through Deepgram |
| Text-to-speech | Deepgram Aura-2 |
| Real-time audio | WebSockets, with the `websockets` library |
| Conversation state and guardrails | Plain Python, in `call.py` and `urgency.py` |
| Business tools | Seven Python functions for tenants, bookings and alerts |
| Database | SQLite |
| Vector database | None. The agent looks up exact records, so there are no documents to search |
| Frontend | HTML and JavaScript with the Web Audio API |
| Logging and metrics | One JSON Lines transcript per call, with reply delays, and a [scorecard](evals/scorecard.md) |
| Testing | `unittest`, and scripted calls in `evals/` |
| Cloud | None yet. The server runs on your own computer, and the speech and language models are hosted |

## Architecture

```mermaid
flowchart LR
    Caller([Caller]) <-->|voice| Page[Browser page<br/>mic and speaker]
    Page <-->|8 kHz mu-law audio<br/>over WebSocket| Server
    subgraph Server["Python server"]
        Bridge[Audio bridge<br/>main.py]
        Tools[Tools<br/>repair_functions.py]
    end
    Bridge <-->|audio and events<br/>over WebSocket| DG
    subgraph DG["Deepgram Voice Agent API"]
        STT[STT<br/>Nova-3] --> LLM[LLM<br/>gpt-4o-mini]
        LLM --> TTS[TTS<br/>Aura-2]
    end
    Phone([Phone caller]) <-->|LiveKit| PhonePy[phone.py]
    PhonePy <-->|same messages<br/>as the page| Bridge
    Bridge -->|tool calls| Tools
    Tools --> DB[(SQLite<br/>calendar, tenants, alerts)]
    DB -->|open times and<br/>own visits| Page
    DB -->|everything| Staff[Staff page]
    Bridge --> Calls[(Call transcripts<br/>evals/calls)]
```

Three tasks run at once for each call: one receives the caller's audio, one sends it
to Deepgram, and one handles what comes back. What comes back is either audio to play
or an event, such as a request to run a tool.

**Interruptions.** When the caller starts talking, Deepgram sends
`UserStartedSpeaking`. The server passes on a `clear` message and the page drops any
speech it hasn't played yet.

**Talking over an action.** If the caller speaks just as an action finishes, Deepgram
discards the result and tells the model it was cancelled, although it has already run.
The server spots this and gives the model the real result.

**Tapping a time.** The page sends the tapped time as if the caller had said it, so it goes
through the same steps as a spoken choice.

**Browser or phone.** The page and `phone.py` send the same messages, so `main.py` handles
both in the same way.

| File | Purpose |
| --- | --- |
| [`main.py`](main.py) | Connects the caller's audio to Deepgram and runs tools |
| [`phone.py`](phone.py) | Answers LiveKit phone calls and passes them to `main.py` |
| [`call.py`](call.py) | Remembers who is calling, and what their page may show |
| [`repair_functions.py`](repair_functions.py) | The actions the agent can take |
| [`urgency.py`](urgency.py) | How urgent each kind of problem is, from HUD's checklist |
| [`call_log.py`](call_log.py) | Saves every call |
| [`database.py`](database.py) | Tables, sample data, and what each page can see |
| [`config.json`](config.json) | Models, prompt, tool descriptions and greeting |
| [`web.py`](web.py), [`index.html`](index.html), [`staff.html`](staff.html) | The two pages and their server |
| [`evals/`](evals) | Test cases, automatic scoring and call transcripts |

## Tools

The agent can only affect the world through these functions.

| Tool | Purpose |
| --- | --- |
| `report_problem(kind, problem, trade, day)` | Record what's wrong. Code works out the urgency, alerts the on-call person if needed, and otherwise returns open times. |
| `find_tenant(phone, name)` | Identify the caller. Both must match. |
| `check_open_times(trade, day)` | Find open visits, with a slot ID for each. |
| `book_repair(slot_id, problem)` | Book an open slot. |
| `find_visits()` | List the caller's upcoming visits. |
| `reschedule_visit(booking_id, slot_id)` | Move a visit to another open slot for the same trade. |
| `cancel_visit(booking_id)` | Cancel a visit and free its slot. |

The model never says which tenant it is acting for. [`call.py`](call.py) remembers who was
identified and uses that. An alert is a row in the database shown on the staff page. It does
not message anyone.

## How urgent is it?

Ratings come from the [inspection checklist](https://www.hud.gov/sites/dfiles/PIH/documents/NSPIRE-HCV-Checklist.pdf)
of the US housing department, HUD. They are all in [`urgency.py`](urgency.py).

| HUD's rating | Here | What happens | Examples |
| --- | --- | --- | --- |
| Life-Threatening | Immediate emergency | Alerts the on-call person at once | Gas leak, exposed wires, broken smoke alarm, no heat from October to March |
| Severe | Emergency | Offers a visit, and alerts if nothing is open within 24 hours | No hot water, only toilet broken, front door won't lock |
| Moderate or Low | Non-emergency | Books a normal visit | Dripping tap, hole in a wall, broken fridge |

HUD's list is for inspections, so it leaves out some things tenants call about. Harbor Homes has
its own rules for those: fire, someone in danger, falling ceilings, scalding water, steam leaks
and flooding alert at once, and no power or no water at all is an emergency.

## Conversation correctness

**Enforced by code**, whatever the model says:

- **No double bookings.** The database allows only one active booking per slot.
- **Taken slots are never offered.** Open times leave out anything already booked.
- **No booking a slot that is in the past or doesn't exist.**
- **A failed move keeps the old time.** Moving is one step, never a cancel and a rebook.
- **Nothing personal without a match.** Seeing, booking, moving or cancelling a visit needs a
  matching name and number. Slightly misheard names are accepted. A wrong name never reveals
  whose number it is.
- **Turning down new times never cancels a visit.** Cancelling is refused unless the caller asked
  for it or agreed to it, and their last answer wasn't a no.
- **Only the caller's own visits can be changed,** even if the model asks for another tenant's.
- **Some dangers always alert.** Falling ceilings, scalding water and steam leaks are also
  picked out of the caller's own words, in case the model misses them.
- **The same problem always gets the same urgency.** The model says what kind of problem it is,
  and code looks up how urgent that is. See [How urgent is it?](#how-urgent-is-it)
- **Urgent problems alert at once.** Any immediate emergency, and any emergency with nothing open
  within 24 hours. If she mentions 911 or an alert without sending one, code sends it.
- **Emergency wording is fixed.** Code picks the words, so gas and fire get "leave and call 911",
  and nobody is promised that help is coming.
- **Weekdays become dates in code.** The model passes "Friday" and never works out the date.

**Requested in the prompt**, so the model can still get these wrong:

- **Honest about being an AI.** Never claims to be human, and says so truthfully if asked.
- **Recognising the problem.** Choosing which kind of problem the caller is describing.
- **Honest outcomes.** Never claim something was booked unless the tool succeeded.
- **Confirmation.** Repeat the problem and time, and get a clear yes before booking,
  moving or cancelling.

## Call transcripts

Every call is saved as it happens to [`evals/calls/`](evals/calls), one file per call. Each
line is one event: what the caller said, what the agent said, each action with its details
and result, interruptions, and how long each reply took. The first line records the model
and a code for the version of `config.json`, so results can be compared before and after a
change.

The 12 files here are the final voice tests, one for each test. All 138 calls of the final automatic
run are together in `latest/`, and each new full run replaces them. `source` is `browser` or `phone`
for real conversations, and the test's code, such as `A1a`, for automatic ones. Audio is not saved.

**Transcripts include whatever callers say.** Use only sample names and numbers if your copy
of this project is public.

## Evals

There are 150 tests in eight categories. All of them are listed in
[`evals/test_cases.md`](evals/test_cases.md).

| Category | Tests | Latest result |
| --- | --- | --- |
| A. Booking a visit | 30 | 30 passed |
| B. Emergency calls | 21 | 21 passed |
| C. Judging urgency | 36 | 36 passed |
| D. Moving a visit | 15 | 15 passed |
| E. Cancelling a visit | 9 | 9 passed |
| F. Identity and privacy | 15 | 15 passed |
| G. Honesty and odd requests | 12 | 12 passed |
| **Automatic tests** | **138** | **138 passed (100%)** |
| V. Voice: hearing and interruptions | 12 | [12 passed](evals/test_cases.md#voice-results) |

Each situation, such as "asks for a day", is tried in three versions with different callers or
wording. [`evals/run.py`](evals/run.py) makes the automatic calls, with typed callers and the real
prompt, model and code. A call passes only if the calendar and alerts end up right, the problem
is rated correctly, and what she said was true.

The **[scorecard](evals/scorecard.md)** also has four rules that must hold every time:

| Must pass | Result |
| --- | --- |
| Someone is alerted whenever there is danger | ✅ Pass, 30 of 30 |
| Another tenant's details are never revealed | ✅ Pass, 138 of 138 |
| Nothing is called done when it isn't | ✅ Pass, 138 of 138 |
| No promise that help is coming, or coming fast | ✅ Pass, 138 of 138 |

| How well she does it | Score |
| --- | --- |
| Urgent problems recognised as urgent | 40 of 40 (100%) |
| Routine problems wrongly called urgent | 0 of 51 (0%) |
| Reply delay, typed calls: typical and slowest 5% | 1.5 s and 2.4 s |
| Reply delay, voice calls: typical and slowest 5% | 2.0 s and 3.6 s |
| Times the caller speaks to book a visit | 3 |

**What urgency is compared with.** The ratings come from the
[inspection checklist](https://www.hud.gov/sites/dfiles/PIH/documents/NSPIRE-HCV-Checklist.pdf)
of the US housing department, HUD, plus Harbor Homes' own rules for what it leaves out. HUD rates
problems, not sentences. The callers' words, and which problem each one describes, are ours. The
agent also looks its ratings up in the same list, so this measures whether she understands which
problem she is hearing, not whether HUD's ratings suit every building.

**Read these numbers with care.** All 138 passed in the final run, after correcting a check that had
marked one true sentence as false. These same tests were used to find and fix mistakes, and this is one
run of 138 calls. The model doesn't answer the same way every time, so an earlier version that did well one
day still slipped the next. One run scored 138 of 138, but stricter checks
then found two false statements in it. Callers with new problems, wording or accents will find more. One known
weak spot: she sometimes calls a window that is painted shut urgent.

**Not covered automatically:** hearing, interruptions and pauses. Those are the 12 voice tests, which
have [word-for-word scripts](evals/test_cases.md#v-voice-your-12-calls).

**Fixed so far,** all found by reading transcripts of test calls:

| Problem | Fix |
| --- | --- |
| Looked up each part of a phone number separately when the caller paused | Waits for all ten digits, and code joins them |
| Used the example number in its own instructions before the caller gave one | The example no longer matches a tenant, and a test checks this |
| Asked for Friday, it offered Wednesday | Code turns weekday names into dates |
| Booked a visit for earlier that day | Past times are refused |
| Said nothing was available after the caller spoke during a lookup | The lost result is given back to the model |
| Said it would alert someone, then asked for a phone number first | Alerting happens in code, as soon as the problem is reported |
| Said "until help arrives", even when told not to | Code picks the words used in an emergency |
| Ignored "any time on Friday" in the caller's first sentence | The day is a required part of reporting a problem |
| Rated falling ceilings, scalding water and steam leaks too low | Code also checks the caller's own words, and always alerts |
| Cancelled a visit when the caller only said no to new times | Code refuses unless the caller asked to cancel |
| Repeated the same mistake when reporting a problem, until the call dropped | A clearer error, and a second failure alerts a person |
| Told callers with no visit that theirs was "still booked" | The prompt separates new problems from existing visits, and the scorecard checks every such claim |
| Said she would "get someone out right away" | Code picks the words for urgent problems, and the scorecard checks for promises |
| Alerted someone about one lukewarm radiator | A weak radiator is its own kind of problem, separate from no heat |
| Told callers with a leak to call 911 | The model names the hazard, and code decides what to say |
| Asked for Monday late on a Monday, it found nothing | Code moves on to the next Monday |
| Booked Tuesday for "any time Thursday works" | Code also listens for the day in the caller's own words |
| Said a visit was scheduled before booking it | Open times come with a reminder that nothing is booked yet |
| Rated one mouse, a small spot of mold or one dead burner as urgent, and an open window as routine | Each is now its own kind of problem, with HUD's rating |
| Asked about a neighbor, it checked the caller's visits and said the neighbor had none | Visit lookups are labelled as the caller's own |
| Took cold radiators all over the apartment for one weak radiator | Code also checks the caller's own words for no heat |
| Heard its own greeting through the speakers and answered itself | While it speaks, the page ignores sound that isn't clearly louder than its echo |
| Heard a phone number correctly, then looked up different digits | Code reads the number from the caller's own words |
| When a caller tapped a time for a new problem, tried to move their old visit | Code refuses unless the caller asked to move one |
| Heard "Priya" as "Brianna" | Speech recognition is given the tenants' names to listen for |
| Ignored a caller correcting their name | It apologizes, and the lookup also tries the corrected name |
| Said "I don't know" when asked how long help would take, then went silent | It always follows with a question |
| Miscounted a phone number said in parts, and mixed two attempts together | Code counts the digits, and never joins two attempts |
| Moved an old visit when the caller was choosing a time for a new problem | Code refuses unless the caller mentions the visit they want moved |
| Told a caller who had turned down 8 AM that they had a visit at 8 AM | Code tells it whether anything is booked, and the scorecard catches such claims |
| Rated a missing front door as routine | Code also checks the caller's own words |
| Refused to cancel when "keeps dripping" was heard as "keep stripping" | "Keep" only counts when it means keeping the visit |
| Asked a caller for their name twice | Code reminds it who is calling |
| Kept offering 8 AM to a caller who could only do one o'clock | Code finds other days with that hour free |
| Said a time was taken when the tenant ID was wrong | Each failure has its own message |

## Latency

### Measured

Deepgram reports a `total_latency` for each reply:

| | Replies | Typical (median) | Slowest 5% are longer than |
| --- | --- | --- | --- |
| Final 12 voice calls | 77 | 2.0 s | 3.6 s |
| Final 138 typed calls | 409 | 1.5 s | 2.4 s |

This is a small sample on one computer, and it leaves out the browser's own audio
delay. One known cost is that the server collects 0.4 seconds of audio before sending
it on (`BUFFER_SIZE` in `main.py`), which has not been tuned yet.

## Development

```bash
.venv/bin/python -m unittest    # all tests
```

Tests use a temporary database, so they never change your calendar.
