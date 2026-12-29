# Your Business Manager (YBM)

Team Quest, Outclass 2026–27. An AI agent that answers a business's Instagram enquiries, checks whether
a lead is a good fit, books a call, and hands the chat to a person when it should not decide itself.
One engine works for every business; the details of each business are in one file in `businesses/`.

## Start (once)

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Clone this repository and open a terminal in its folder.
3. Run `uv run chat.py`. It asks for your own Claude API key and saves it in `.env`, which stays on your computer.

**Never put `.env`, a key or a lead's data in Git, and never send a key in a chat.**

## Commands

| Command | What it does |
|---|---|
| `uv run chat.py --lead priya` | Talk to the agent as a lead |
| `uv run leads.py` | Saved leads |
| `uv run calls.py` | Booked calls |
| `uv run inbox.py` | Chats handed to the human |
| `uv run remind.py` | Send due reminders |
| `uv run label.py NAME` | Give your own answers for the 30 test chats |
| `uv run evaluate.py` | Score the agent against those answers |
| `uv run server.py` | Connect to Instagram through ManyChat ([steps](MANYCHAT_SETUP.md)) |
| `uv run pytest` | Free rule tests, without Claude |

## Where things are

- `ybm/brain.py`: what Claude reads and writes
- `ybm/graph.py`: the LangGraph flow and the rules that decide
- `ybm/booking.py`, `handoff.py`, `reminders.py`, `memory.py`: calls, human handoff, reminders, saved chats
- `ybm/manychat.py`, `mailroom.py`, `worker.py`: messages in and out of Instagram

## Working together

- **Pull** before you start. Make a branch, commit, push, and open a pull request.
- Run `uv run pytest` before you push.
- Label the 30 chats separately, and do not open each other's file in `evaluation/labels/` before both are done.

## Not done yet

Real ManyChat, Google Calendar, Gmail and hosting are not connected. The calendar, alerts and emails are
practice versions saved on your own computer. The agent's accuracy has not been measured yet.
