# 🇳🇱 Todoist → Anki (Dutch)

Turns Todoist tasks like `eisen = to demand` into Anki notes, using AnkiConnect.

Tasks live in the **Moving** project, **Dutch** section, and carry the label **@anki**.
For every such task the script:

1. Parses the title as `<Dutch> = <English>`.
1. Picks a note type from the Dutch deck tree (see [Task format](#-task-format)).
1. Adds the note to Anki through [AnkiConnect](https://github.com/FooSoft/anki-connect).
1. Labels the task `anki-done` and closes it.
1. Sends a Pushover notification with the run summary.

Anything it can't handle confidently is instead labelled `anki-review` with a comment
explaining why, and left open for you to do by hand.

## 📝 Task format

| Task title | Note type | Fields filled |
|---|---|---|
| `eisen = to demand` | Dutch Verb | Infinitive, English |
| `de eis = the demand` | Dutch Noun | Article, Noun, English |
| `gewone = ordinary` | Dutch Vocabulary | DutchWord, EnglishWord |
| `Ik ergerde me iets = I was annoyed by` | Dutch Grammar (Cloze) | flagged for review (never auto-added) |

Classification is deliberately dumb:

* contains a space → *Dutch Grammar (Cloze)* → **flagged for review**, not added
* a single word ending in `-en` → *Dutch Verb*
* a single capitalised word → *Dutch Noun*
* anything else → *Dutch Vocabulary*

A leading `de`/`het` is split off the Dutch side into the `Article` field for nouns.
A task with no `=` (or an empty side) is flagged for review.

Every note the script creates is tagged `todoist-review` in Anki, because some of its fields are
left blank. Search `tag:todoist-review` in the Anki browser to find them, and remove the tag once
a note is filled in. This is separate from the `anki-review` label, which marks Todoist tasks that
were **not** added.

## 🧰 Requirements

*   Python 3.11+
*   A Todoist API token
*   Anki desktop running with the **AnkiConnect** add-on (code `2055492159`), reachable at `ANKI_URL`
*   The following Python packages:

    ```shell
    pip install -r requirements.txt
    ```

    *   requests
    *   todoist-api-python

## ⚙️ Environment variables

| Environment Variable | Required | Default | Description |
|---|---|---|---|
| `TODOIST_TOKEN` | Yes | - | Todoist API token ([get one here](https://todoist.com/app/settings/integrations/developer)) |
| `ANKI_URL` | No | `http://127.0.0.1:8765` | AnkiConnect endpoint. AnkiConnect only listens on the Anki desktop machine; use a tunnel (e.g. `tailscale serve`) or the MacBook itself. |
| `ANKI_API_KEY` | No | - | Only if you set `apiKey` in the AnkiConnect add-on config |
| `PUSHOVER_APP_TOKEN` | No | - | Pushover application token. Notification is skipped if unset |
| `PUSHOVER_USER_KEY` | No | - | Pushover user key. Notification is skipped if unset |

## ▶️ Usage

```shell
# Check that the note types and field names in MODELS exist in Anki
./todoist_anki_dutch.py --show-models

# See what would happen without changing anything
./todoist_anki_dutch.py --dry-run

# Real run, then push the new notes to AnkiWeb
./todoist_anki_dutch.py --sync
```

Flags:

| Flag | Effect |
|---|---|
| `--show-models` | List the four note types, decks and field mappings, and flag anything `MISSING`. Changes nothing, sends no notification. |
| `--dry-run` | Log the actions instead of applying them. |
| `--sync` | Call AnkiConnect's `sync` action after adding notes, so the new cards reach AnkiWeb and your iPhone on the next sync. |
| `--no-close` | Relabel the task `anki-done` (and comment) but leave it open. |

## 🕰️ Automation (Cronicle)

*   Create a “Python Script” job.
*   Command: `/usr/bin/python3 /path/to/todoist_anki_dutch.py --sync`
*   Environment: set `TODOIST_TOKEN`; optionally `ANKI_URL`, `ANKI_API_KEY`, `PUSHOVER_APP_TOKEN`, `PUSHOVER_USER_KEY`.
*   Schedule: as often as you like — the script is idempotent (existing notes are detected by tag/note and skipped).

Note: AnkiConnect must be running, which means **Anki desktop must be open on the MacBook**.
If the MacBook is asleep the run fails with “AnkiConnect not reachable” and you get a high-priority Pushover alert instead of a silent loss.

## 🪪 License

MIT License © Garrett Heath Koller
