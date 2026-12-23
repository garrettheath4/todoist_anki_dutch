#!/usr/bin/env python3
"""
todoist_anki_dutch.py
----------------------------------------
Turns Todoist tasks into Anki notes via AnkiConnect.

Task convention:  <Dutch> = <English>, e.g.
    eisen = to demand
    de eis = the demand
    Ik ergerde me iets = I was annoyed by

Looks at tasks in project "Moving" / section "Dutch" carrying the label "anki",
works out which Dutch note type they belong to, adds the note through
AnkiConnect, then labels the task "anki-done" and closes it.
A Pushover notification is sent after every run.

Required environment:
 - TODOIST_TOKEN
Optional environment:
 - ANKI_URL (default http://127.0.0.1:8765)
 - ANKI_API_KEY (only if "apiKey" is set in the AnkiConnect add-on config)
 - PUSHOVER_APP_TOKEN, PUSHOVER_USER_KEY (notifications are skipped if unset)

Required Packages:
 - requests
 - todoist-api-python
"""

import argparse
import logging
import os
import re
import sys
import time

import requests
from todoist_api_python.api import TodoistAPI

ANKI_URL = os.environ.get("ANKI_URL", "http://127.0.0.1:8765").rstrip("/")
ANKI_KEY = os.environ.get("ANKI_API_KEY")
TODOIST_TOKEN = os.environ.get("TODOIST_TOKEN")

MAX_RETRIES = 5
RETRY_BACKOFF_BASE_SECONDS = 2

PROJECT_NAME = "Moving"
SECTION_NAME = "Dutch"
LABEL_NEW = "anki"            # trigger
LABEL_DONE = "anki-done"      # card created
LABEL_REVIEW = "anki-review"  # needs a human

# Logical note type -> Anki note type, deck and field names.
# "auto": False -> the entry is never written automatically; it is flagged for review.
# Field map keys: "dutch" (front), "english" (back), "article" (optional).
MODELS = {
    "noun": {
        "modelName": "Dutch Noun",
        "deckName": "Dutch::Nouns",
        "auto": True,
        "fields": {"dutch": "Noun", "article": "Article", "english": "English"},
    },
    "verb": {
        "modelName": "Dutch Verb",
        "deckName": "Dutch::Verbs",
        "auto": True,
        "fields": {"dutch": "Infinitive", "english": "English"},
    },
    "vocab": {
        "modelName": "Dutch Vocabulary",
        "deckName": "Dutch::Vocabulary",
        "auto": True,
        "fields": {"dutch": "DutchWord", "english": "EnglishWord"},
    },
    "grammar": {
        "modelName": "Dutch Grammar (Cloze)",
        "deckName": "Dutch::Grammar",
        "auto": False,
        "fields": {"dutch": "Text", "english": "English"},
    },
}

ARTICLE_RE = re.compile(r"^(de|het)\s+", re.IGNORECASE)


def request_with_retry(method: str, url: str, **kwargs) -> requests.Response:
    """Issue a request, retrying with exponential backoff on 5xx responses or connection errors."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.request(method, url, **kwargs)
        except requests.exceptions.ConnectionError as exc:
            if attempt == MAX_RETRIES:
                raise
            delay = RETRY_BACKOFF_BASE_SECONDS ** attempt
            logging.warning("Connection error on attempt %d/%d: %s. Retrying in %ds…",
                            attempt, MAX_RETRIES, exc, delay)
            time.sleep(delay)
            continue

        if resp.status_code >= 500 and attempt < MAX_RETRIES:
            delay = RETRY_BACKOFF_BASE_SECONDS ** attempt
            logging.warning(
                "Server error %d on attempt %d/%d for %s. Retrying in %ds…",
                resp.status_code, attempt, MAX_RETRIES, url, delay,
            )
            time.sleep(delay)
            continue

        return resp

    raise RuntimeError("unreachable")  # loop always returns or raises


# --------------------------------------------------------------------------- #
# Pushover
# --------------------------------------------------------------------------- #
def notify(title: str, message: str, priority: int = 0) -> None:
    token = os.environ.get("PUSHOVER_APP_TOKEN")
    user = os.environ.get("PUSHOVER_USER_KEY")
    if not token or not user:
        logging.warning("Pushover env vars missing; skipping notification")
        return
    body = {
        "token": token,
        "user": user,
        "title": title,
        "message": message[:1024],
        "priority": priority,
    }
    if priority == 2:
        body["retry"] = 60
        body["expire"] = 3600
    try:
        resp = request_with_retry("POST", "https://api.pushover.net/1/messages.json",
                                  data=body, timeout=15)
        if resp.status_code != 200:
            logging.error("Pushover rejected the message: %s %s", resp.status_code, resp.text)
    except Exception as exc:  # noqa: BLE001
        logging.error("Pushover notification failed: %s", exc)


# --------------------------------------------------------------------------- #
# AnkiConnect
# --------------------------------------------------------------------------- #
class AnkiError(RuntimeError):
    pass


class Anki:
    def __init__(self, url: str = ANKI_URL, key: str | None = ANKI_KEY):
        self.url, self.key = url, key
        logging.debug("Anki.url = " + self.url)
        self.session = requests.Session()

    def invoke(self, action: str, **params):
        body = {"action": action, "version": 6, "params": params}
        if self.key:
            body["key"] = self.key
        else:
            logging.warning("Anki API key is not set. Set it with ANKI_API_KEY environment variable.")
        resp = self.session.post(self.url, json=body, timeout=60)
        resp.raise_for_status()
        out = resp.json()
        if out.get("error") is not None:
            raise AnkiError(f"{action}: {out['error']}")
        return out.get("result")


def already_added(anki: Anki, model_name: str, dutch: str, task_id: str) -> bool:
    if anki.invoke("findNotes", query=f"tag:z-todoist-{task_id}"):
        return True
    escaped = dutch.replace('"', "")
    return bool(anki.invoke("findNotes", query=f'note:"{model_name}" "{escaped}"'))


# --------------------------------------------------------------------------- #
# Todoist (official SDK: todoist-api-python)
# --------------------------------------------------------------------------- #
def flatten(pages):
    """SDK list methods return an iterator of pages; give back flat objects."""
    for page in pages:
        yield from page


def section_ids(api: TodoistAPI, project_name: str, section_name: str) -> tuple[str, str]:
    project = next(p for p in flatten(api.get_projects()) if p.name == project_name)
    section = next(
        s for s in flatten(api.get_sections(project_id=project.id)) if s.name == section_name
    )
    return project.id, section.id


def relabel(api: TodoistAPI, task, remove: str, add: str) -> None:
    labels = [l for l in (task.labels or []) if l != remove]
    if add not in labels:
        labels.append(add)
    api.update_task(task.id, labels=labels)


def finish(api: TodoistAPI, task, note_id, close: bool = True) -> None:
    relabel(api, task, LABEL_NEW, LABEL_DONE)
    if note_id:
        api.add_comment(content=f"Added to Anki (note id {note_id})", task_id=task.id)
    if close:
        api.complete_task(task.id)


def flag_for_review(api: TodoistAPI, task, reason: str, dry_run: bool) -> None:
    if dry_run:
        logging.info("[dry-run] REVIEW %s %r: %s", task.id, task.content, reason)
        return
    relabel(api, task, LABEL_NEW, LABEL_REVIEW)
    api.add_comment(content=f"Not added automatically: {reason}", task_id=task.id)


# --------------------------------------------------------------------------- #
# Parsing + classification
# --------------------------------------------------------------------------- #
def parse_title(title: str):
    if "=" not in title:
        return None
    nl, en = (part.strip() for part in title.split("=", 1))
    if not nl or not en:
        return None
    article = None
    m = ARTICLE_RE.match(nl)
    if m:
        article = m.group(1).lower()
        nl = nl[m.end():].strip()
    return {"dutch": nl, "english": en, "article": article, "raw": title}


def classify(entry) -> tuple[str, str]:
    d = entry["dutch"]
    if " " in d:
        return "grammar", "multi-word -> sentence/expression"
    if d.lower().endswith("en"):
        return "verb", "single word ending in -en"
    if d[:1].isupper():
        return "noun", "capitalised single word"
    return "vocab", "single word, default"


def anki_fields(spec: dict, entry) -> dict:
    out = {}
    for logical, actual in spec["fields"].items():
        if logical == "dutch":
            out[actual] = entry["dutch"]
        elif logical == "english":
            out[actual] = entry["english"]
        elif logical == "article" and entry["article"]:
            out[actual] = entry["article"]
    return out


# --------------------------------------------------------------------------- #
def check_models(anki: Anki) -> int:
    names = set(anki.invoke("modelNames"))
    decks = set(anki.invoke("deckNames"))
    bad = 0
    for key, spec in MODELS.items():
        model_ok = spec["modelName"] in names
        deck_ok = spec["deckName"] in decks
        print(
            f"{key:8} model={spec['modelName']!r} [{'OK' if model_ok else 'MISSING'}]  "
            f"deck={spec['deckName']!r} [{'OK' if deck_ok else 'will be created'}]"
        )
        if not model_ok:
            bad += 1
            continue
        actual = set(anki.invoke("modelFieldNames", modelName=spec["modelName"]))
        missing = [f for f in spec["fields"].values() if f not in actual]
        print(f"         fields:  {sorted(actual)}")
        print(f"         mapping: {spec['fields']}" + (f"  MISSING: {missing}" if missing else ""))
        bad += bool(missing)
    return 1 if bad else 0


def run(args) -> tuple[int, str]:
    anki = Anki()
    try:
        anki.invoke("version")
    except Exception as exc:  # noqa: BLE001
        return 2, f"AnkiConnect not reachable at {ANKI_URL}: {exc}"

    if args.show_models:
        return check_models(anki), ""

    if not TODOIST_TOKEN:
        return 1, "TODOIST_TOKEN is not set"

    api = TodoistAPI(TODOIST_TOKEN)
    pid, sid = section_ids(api, PROJECT_NAME, SECTION_NAME)
    logging.debug("Project %r -> %s, section %r -> %s", PROJECT_NAME, pid, SECTION_NAME, sid)
    tasks = flatten(api.get_tasks(project_id=pid, section_id=sid, label=LABEL_NEW))

    stats = {"added": 0, "skipped": 0, "review": 0, "failed": 0}

    for task in tasks:
        labels = task.labels or []
        if LABEL_NEW not in labels or LABEL_DONE in labels:
            continue
        logging.debug("Considered task: %s", task)

        entry = parse_title(task.content)
        if not entry:
            logging.warning("No '<dutch> = <english>' separator in: %r", task.content)
            flag_for_review(api, task, "no '<dutch> = <english>' separator", args.dry_run)
            stats["review"] += 1
            continue

        mkey, why = classify(entry)
        spec = MODELS[mkey]
        if not spec["auto"]:
            logging.info("Flagged for review: %r -> %s (%s)", task.content, mkey, why)
            flag_for_review(api, task, f"classified as {mkey} ({why}) - add by hand", args.dry_run)
            stats["review"] += 1
            continue

        fields = anki_fields(spec, entry)

        if already_added(anki, spec["modelName"], entry["dutch"], task.id):
            logging.info("Skipping (already in Anki): %r", task.content)
            if args.dry_run:
                logging.debug("[dry-run] SKIP (already in Anki) %r", task.content)
            else:
                finish(api, task, None, close=not args.no_close)
            stats["skipped"] += 1
            continue

        if args.dry_run:
            logging.info("[dry-run] ADD %r -> %s (%s) fields=%s",
                         task.content, spec["modelName"], why, fields)
            continue

        try:
            note_id = anki.invoke(
                "addNote",
                note={
                    "deckName": spec["deckName"],
                    "modelName": spec["modelName"],
                    "fields": fields,
                    # todoist-review: blank fields still need filling in by hand
                    "tags": ["todoist-auto", "todoist-review", f"z-todoist-{task.id}"],
                    "options": {"allowDuplicate": False},
                },
            )
        except Exception as exc:  # noqa: BLE001
            logging.error("addNote failed for %r: %s", task.content, exc)
            api.add_comment(content=f"Anki addNote failed: {exc}", task_id=task.id)
            stats["failed"] += 1
            continue

        if note_id is None:  # duplicate rejected by Anki
            finish(api, task, None, close=not args.no_close)
            stats["skipped"] += 1
        else:
            finish(api, task, note_id, close=not args.no_close)
            stats["added"] += 1
        logging.info("Added %r -> %s (note %s)", task.content, spec["modelName"], note_id)
        time.sleep(0.1)

    synced = False
    if args.sync and not args.dry_run and stats["added"]:
        try:
            anki.invoke("sync")
            synced = True
            logging.info("AnkiWeb sync requested")
        except Exception as exc:  # noqa: BLE001
            logging.error("AnkiWeb sync failed: %s", exc)
            stats["failed"] += 1
            stats["sync_error"] = str(exc)

    summary = (
        f"added={stats['added']} skipped={stats['skipped']} "
        f"review={stats['review']} failed={stats['failed']}"
        + (f" (sync error: {stats['sync_error']})" if stats.get("sync_error") else "")
        + (f" | synced={synced}" if args.sync else "")
    )
    logging.info("Summary: %s", summary)
    return (1 if stats["failed"] else 0), summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--show-models", action="store_true",
                    help="print note types, decks and field mapping, then exit")
    ap.add_argument("--dry-run", action="store_true", help="change nothing")
    ap.add_argument("--sync", action="store_true", help="AnkiWeb sync at the end")
    ap.add_argument("--no-close", action="store_true", help="label but do not close tasks")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG,
                        format="%(asctime)s %(levelname)s %(message)s")
    logging.debug("todoist_anki_dutch.py main(): Parsed arguments. Running arguments...")

    try:
        code, summary = run(args)
    except Exception as exc:  # noqa: BLE001
        logging.exception("Crashed")
        code, summary = 1, f"crashed: {exc!r}"

    if not args.show_models:
        if code == 0:
            if summary == "added=0 skipped=0 review=0 failed=0":
                notify("Dutch Todoist → Anki", summary or "run finished", priority=-2)
            else:
                notify("Dutch Todoist → Anki", summary or "run finished", priority=0)
        else:
            notify("Dutch Todoist → Anki: run had problems", summary, priority=1)
    else:
        if code != 0:
            logging.error("todoist_anki_dutch.py --show-models returned code " + str(code) + ": " + summary)

    return code


if __name__ == "__main__":
    sys.exit(main())
