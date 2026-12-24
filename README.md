# Glossary translation studio

Translate as a team with one glossary, a memory of approved sentences and a second pair of eyes.

![A document in the editor, with an earlier translation beside the segment](docs/images/main.png)

## What it does

For teams that translate text documents and want the same words every time.

- **Projects.** One pair of languages with its glossary, translation memory and documents.
- **Glossary.** Required translations, forbidden ones and notes. Type them in or import a CSV.
- **Translation memory.** Approved sentences are stored and offered again. TMX import and export connect it to other tools.
- **Editor.** A document is split into sentences. Beside each one you see similar earlier translations, its terms and its history.
- **Fill from memory.** Puts the best earlier translation into every empty segment. Numbers are updated when that is safe.
- **Drafts by AI**, if you switch it on.
- **Review.** Somebody else has to approve a translation. A reviewer can send it back with a comment.
- **Quality page.** Approved share, correct terms, reuse of the memory, and sentences that were translated in two ways.
- **Export** as text, with the white space of the original.

![A segment that uses a forbidden word cannot be submitted without a reason](docs/images/rule.png)

## How it works

```
text ──► sentences ──► fill from memory ──┐
                  ├──► draft by AI ───────┼──► draft ──► submit ──► review ──► approved ──► export
                  └──► written by hand ───┘    checks    checks     another        │
                                                                    person         ▼
                                              next document ◄──────────── translation memory
```

1. A document is split at the ends of sentences. The white space between them is kept, so the export has the same layout.
2. Similar text is scored by an edit distance in words, from 0 to 100. Only identical text has 100. If two sentences differ only in numbers, the earlier translation gets the new numbers, unless the change is ambiguous.
3. If the source language is English, a small embedding model on your server also finds sentences with a similar meaning.
4. Each translation is checked. A missing term, a forbidden word, or a changed placeholder or tag is an error. It stops submitting and approving until somebody fixes it or writes down a reason. Other numbers, or text left as it was, give a warning.
5. An approval and its entry in the memory are saved together.

## Where AI is used, and how it is checked

**Claude drafts empty segments** when a person asks for it. It gets the sentences, the glossary terms in them and up to three similar approved translations. Code then checks each draft for terms, forbidden words, placeholders and tags. Drafts with an error are not stored. They are listed with the reason. Every stored draft still has to be submitted and then approved by a second person.

**The search by meaning** uses an embedding model that runs in the worker. Nothing is sent anywhere for it.

**Without AI**, only the draft button stops working, and it says why. The split, glossary, memory, checks and figures are ordinary code.

## How good it is

`uv run pytest tests/unit/test_glossary_translation_studio.py` checks these numbers. The data is `tests/translation_studio_cases.json`: a few English and Spanish sentences written by hand for this project. It is synthetic and small, so it shows how the rules behave and is not a benchmark.

| What | Result |
|---|---|
| Glossary check, 18 translations of which 8 are wrong | 7 of the 8 found, no false alarm |
| Best match for 18 sentences, from 75% (the default for filling) | 12 matches shown, 9 of them right |
| The same from 60% (used for suggestions) | 14 matches shown, 11 of them right |

The wrong matches are sentences that look alike and mean something else, such as "The payment was successful" and "The payment was unsuccessful". That is why a person has to read every match. The missed term error is "facturación" where "factura" was required: other endings are accepted.

Drafts by the live AI model have not been tried, so nothing is known about their quality.

## Try it with the API

`$KEY` is an API key from the account page, and `$API` is `http://127.0.0.1:8000/api/v1/glossary-translation-studio`.

```sh
curl -G "$API/projects/$PROJECT/memory/search" -H "Authorization: Bearer $KEY" \
  --data-urlencode "q=Please arrive 30 minutes before departure." -d meaning=false
```
```json
{"matches": [{"score": 93, "source": "Please arrive 45 minutes before departure.",
  "target": "Bitte kommen Sie 30 Minuten vor der Abfahrt.", "adapted": true}, …], "similar": [], "meaning": "not_wanted"}
```

```sh
curl "$API/projects/$PROJECT/documents" -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"name": "notice.txt", "text": "Your cabin is ready from 20:00. Breakfast is served on deck 5."}'
```
```json
{"id": "01a2a694-…", "name": "notice.txt", "segments": 2, "approved": 0, "waiting": 2, "task": null, …}
```

```sh
curl "$API/documents/$DOCUMENT/segments?limit=1" -H "Authorization: Bearer $KEY"    # after POST …/fill
```
```json
[{"position": 1, "source": "Your cabin is ready from 20:00.", "target": "Ihre Kabine ist ab 18:00 Uhr bezugsfertig.",
  "status": "draft", "origin": "memory-fuzzy", "score": 93, "translator": "api key", "version": 2,
  "issues": [{"severity": "warning", "rule": "numbers",
              "message": "Numbers differ: 20, 00 in the source, 18, 00 here."}], …}]
```

A key can add, fill and edit. It cannot submit or approve.

## Limits

- **Sizes.** A document has up to 1 million characters and 5,000 segments, a segment 2,000 characters, a glossary 1,000 terms, a TMX file 5 MB and 50,000 entries. The plan limits segments and memory entries together: 500, 5,000 or 20,000. An organization has up to 200 projects.
- **Formats.** Plain text in UTF-8 in and out. No Word, HTML, PDF or subtitle files. Formatting codes inside TMX entries are dropped.
- **Splitting.** Sentences are found by punctuation, also in Chinese, Japanese, Arabic, Hindi and Cyrillic text. The list of abbreviations is English, so "bzw. Das" is split. Thai and other scripts without sentence marks are split only at line ends.
- **Terms.** In the source, a term is found as written or with an English plural. In the translation, other endings are accepted by a rule of thumb, not by a dictionary. This can miss errors and can flag correct words with a changed stem.
- **Meaning search** works only with English as the source language.
- **Two people.** The rule compares accounts. It cannot tell that two accounts belong to one person. TMX import adds to the memory without a review, and it replaces entries with the same source.
- **One memory entry for each source sentence.** The newest approval replaces the earlier one.
- Editing an approved segment reopens it. The memory keeps the approved text until the new one is approved.
- Text that you typed and did not save is lost when you leave the page.

## Data and privacy

- **Stored:** projects, glossaries, documents, translations, every version of a segment with the email address of its author, comments, and the memory with its embeddings. It stays until somebody deletes it. An uploaded TMX file is removed after its import.
- **Who sees it:** every member of the organization, and programs with its API keys. Every member can also delete projects.
- **Sent to Anthropic:** only with "Draft the rest with AI": empty segments, their glossary terms and similar translations.
- **Deletion:** deleting a document removes its segments and their history. Approved sentences stay in the memory. Deleting a project removes everything in it. Backups keep deleted data for up to 14 days.
- Embeddings of sentences that were looked up are kept with a hash of the text, not the text: the last 5,000 for each organization.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/glossary_translation_studio/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
