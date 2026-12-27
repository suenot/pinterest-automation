# pinterest-automation

Read and answer Pinterest direct messages, and publish video Pins, from your own account: from the command line, or through a small local HTTP API.
It drives Pinterest's own web page in [Camoufox](https://github.com/daijro/camoufox), so it needs no API key.

| Command | What it does |
|---|---|
| `pinterest-automation` | Direct messages: list conversations, read, send, and a local HTTP service with new-message events |
| `pinterest-publish` | Publishing: one finished video Pin per request, each request at most once |

> **Know the risk.** Pinterest's rules restrict automated access. Pinterest may ask for a verification, limit the account or suspend it. Use this only for your own account and at a human pace. It is not a tool for mass outreach: an account sends at most 40 direct messages a day unless you change that.

## Install

Needs Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/). macOS or Linux; on Linux also `xvfb`.

```sh
git clone https://github.com/suenot/pinterest-automation
cd pinterest-automation
uv sync --locked
uv run python -m camoufox fetch
uv run pinterest-automation --version
```

Publishing also needs `ffmpeg`: `ffprobe` inspects the video. On Linux install the platform packages Camoufox requires, too.

Dependencies are pinned in `pyproject.toml` and `uv.lock`: Camoufox 0.5.7 with its paired browser 156.0.1-beta.34, Playwright 1.60.0, [inbox-automation](https://github.com/suenot/inbox-automation) 0.3.4 and [metadata-automation](https://github.com/suenot/metadata-automation) 0.2.0. `CAMOUFOX_EXECUTABLE_PATH` selects an already installed paired browser.

The two commands keep separate browser profiles, so sign in once for each one you use.

## Direct messages

### Sign in

```sh
uv run pinterest-automation login --account main
```

A browser window opens. Sign in there; the window closes by itself. The password goes only to Pinterest's page.

### Command line

Every command prints one line of JSON to stdout; diagnostics go to stderr.

```sh
uv run pinterest-automation accounts
uv run pinterest-automation conversations --account main --limit 20
uv run pinterest-automation messages --account main --conversation 1234567890 --limit 20
uv run pinterest-automation send --account main --conversation 1234567890 --request-id hello-1 --text "Hello"
uv run pinterest-automation status --account main --request-id hello-1
uv run pinterest-automation logout --account main
```

| Exit code | Meaning |
|---|---|
| 0 | Done |
| 2 | Wrong input, or a sign-in is needed |
| 3 | Failed before anything was sent |
| 4 | The message left, but Pinterest did not confirm it or the result could not be saved. Look at the conversation; the same request is never sent again |

`messages --before MESSAGE_ID` reads the messages before that one.

A `--request-id` names one message. Once the message has left, repeating the command returns the first result and does not send twice; a request that failed before that (exit code 3) is tried again. `send --dry-run` types the message, checks it, clears the field and does not click Send.

What the page tells Pinterest about messages is held back: read marks, the cleared badge, accepted requests, deleted conversations. The one exception is the message you asked for, and it leaves only when the page's request holds exactly your conversation and text, with nothing attached.

### Local service

```sh
export PINTEREST_AUTOMATION_TOKEN="$(openssl rand -hex 24)"
uv run pinterest-automation serve --port 8800
```

The service keeps one headless browser open per account and listens on 127.0.0.1 only. Every request needs `Authorization: Bearer <token>`.

| Request | Answer |
|---|---|
| `GET /health` | `{status, version, core}` |
| `GET /accounts` | `{accounts: [{account, name, handle, status, error}]}`; status is `signing_in`, `starting`, `ready`, `signed_out` or `error` |
| `POST /accounts` | Opens a sign-in window for a new account: `202 {account, status}` |
| `POST /accounts/{account}/login` | Opens a sign-in window for an account that was signed out |
| `DELETE /accounts/{account}` | Deletes the session from this computer |
| `GET /accounts/{account}/conversations?limit=20` | `{conversations: [...]}`, latest first |
| `GET /accounts/{account}/conversations/{id}/messages?limit=20&before=MESSAGE_ID` | `{messages: [...]}`, newest first |
| `POST /accounts/{account}/conversations/{id}/messages` | Body `{text, request_id}`; answers `{status, message, error}` |
| `GET /events?after=CURSOR&wait=25` | Waits for new messages: `{events: [{account, conversation, message}], cursor, reset}`. `reset: true` means events may have been missed, so read the conversations again |

Errors are `{error: {code, message}}`. New messages are noticed by asking for the list of conversations every 30 seconds. An event carries the newest message of its conversation; when several came together, read the conversation for the rest.

[linkedin-automation](https://github.com/suenot/linkedin-automation), [x-automation](https://github.com/suenot/x-automation) and [instagram-automation](https://github.com/suenot/instagram-automation) serve the same API for LinkedIn, X and Instagram.

### Settings

| Variable | Default | |
|---|---|---|
| `PINTEREST_AUTOMATION_STATE_DIR` | `~/.local/state/pinterest-automation` | Browser profiles and the send journal, readable only by you |
| `PINTEREST_AUTOMATION_DAILY_SENDS` | `40` | Messages an account may send in 24 hours |
| `PINTEREST_AUTOMATION_TOKEN` | | Secret for `serve` |

The journal keeps a digest of each message, not its text.

### Limits

Checked on the live site with an empty inbox: signing in with a saved session, asking for the conversations and message requests, and typing a message without sending it. Reading real conversations and sending were so far checked only in the real browser against an invented page built like Pinterest's.

What was not checked live still needs people with real accounts: [testers wanted](https://github.com/suenot/pinterest-automation/issues/11).

Text messages of up to 1000 characters in existing conversations; most emoji count as two. A message takes about ten seconds, a long one up to a minute, because it is typed key by key in a tab of its own. Shared Pins, boards and profiles are listed by name; they are not downloaded or sent. Accept a message request on Pinterest before answering it.

Whether Pinterest marks a conversation as read when its messages are asked for is not known. So nothing in the background reads a conversation: only `messages` does.

## Publishing

`pinterest-publish` publishes one finished local video Pin through persistent Camoufox. It requires an explicitly bound account, an existing owned board, visibility, both AI disclosure flags, and exact title/description. Calling services own queues and schedules.

The CLI supports repeatable Firefox-session import into persistent Camoufox and a separate visible editor acceptance for Caribbean Awesome. `examples/caribbeanawesome.pre-submit.json` retains schema `1.1.0` and never enables Publish. `examples/caribbeanawesome.publish.json` uses schema `1.2.0`: it binds the freshly uploaded selected draft to the exact saved board, immediate timing, text, destination and AI disclosures before one journaled Publish click. A successful acceptance saves its screenshot, then deletes only its own fresh rehearsal draft through the editor and verifies that deletion. A failed acceptance also cleans up its newly bound draft when possible; an unconfirmed cleanup reports that draft ID for manual review while preserving the original failure.

An initial manual run on 2026-10-06 confirmed `@caribbeanawesome`, the public owner board `caribbean-awesome-videos`, acceptance of a 12,977,531 byte 1080×1920 H.264/AAC video lasting 38.1 seconds, both AI controls, and a publicly readable video Pin. The editor showed `Publishing...` and then reset without a causal result URL. The 2026-10-07 Camoufox acceptance imported the source Firefox session without launching Firefox and rehearsed the exact topbar account, uploaded video bytes, title/description/link, public board and both AI controls through a trial of the final Publish control. No Publish click was made.

The native version source is `pyproject.toml`; `CHANGELOG.md` records releases. This project follows the Pinterest publishing plan and shared publisher contract.

### Browser and profiles

```sh
export PINTEREST_PUBLISH_STATE_DIR="$PWD/.local"
uv run pinterest-publish --version
```

The pinned pair is `camoufox==0.5.7`, `playwright==1.60.0`, and browser `official/156.0.1-beta.34`. The CLI verifies the package versions and selects only the paired browser. An explicit `CAMOUFOX_EXECUTABLE_PATH` must have matching release `version.json` in a parent directory; an isolated macOS installation also needs `application.ini` next to the executable, linked from `../Resources/application.ini`, for the upstream wrapper. It never replaces the global active browser while publishing. See the upstream [persistent context setup](https://camoufox.com/python/usage/) and [Linux virtual display setup](https://camoufox.com/python/virtual-display/).

Each alias has a separate persistent profile and a saved device fingerprint. Missing or unreadable fingerprints are never silently rotated. Visible mode is the default. `--headless` uses Camoufox's virtual display on Linux and ordinary headless mode on macOS. The default command deadline is 1800 seconds; `--timeout-seconds` overrides it. macOS controlled tests use the paired explicit browser; target Linux/Xvfb and default browser-cache selection still need their own acceptance.

### Bind the account and accept the editor

Copy `examples/ui-contract.template.json` into `.local/ui-contract.json`. In a visible Pinterest session, record selectors and exact state labels for the current UI. The target is `Caribbean Awesome`, `@caribbeanawesome`; its canonical profile URL is the identity. Display names alone cannot establish identity. Every selector must resolve uniquely in its documented scope. Selectors for logged-in identity must identify the active account controls, not arbitrary public profile links.

```sh
uv run pinterest-publish login --account caribbeanawesome \
  --profile-url https://www.pinterest.com/caribbeanawesome/ \
  --display-name 'Caribbean Awesome' --ui-contract .local/ui-contract.json
uv run pinterest-publish accounts list
```

To reuse the already authorized Firefox account, supply its explicit source profile. Firefox is only a cookie source; all navigation and verification run in Camoufox, and no interactive login is needed:

```sh
uv run pinterest-publish login --account caribbeanawesome \
  --profile-url https://www.pinterest.com/caribbeanawesome/ \
  --display-name 'Caribbean Awesome' \
  --ui-contract examples/caribbeanawesome.pre-submit.json \
  --firefox-profile '/absolute/path/to/Firefox/profile'
```

The import reads `cookies.sqlite` in read-only mode, includes only ordinary unexpired Pinterest cookies, excludes containers and partitions, preserves host-only domains and paths, and converts millisecond expiry when present. It verifies the active topbar profile URL before binding the alias, restores the previous Pinterest cookies on failure, and retains the same Camoufox profile and fingerprint for later commands. Imported values never appear in JSON output or diagnostics.

For ordinary interactive login, finish login and 2FA in the visible window, then press Enter in the terminal. A bound alias cannot move to another profile, and a profile cannot acquire a second alias. The profile lock covers login, acceptance, publication and reconciliation; a busy profile fails immediately.

The contract contains `schema_version: "1.0.0"`, the exact `target`, `editor_url`, CSS `selectors`, and `labels`. These version numbers describe the local editor evidence separately from editorial metadata. Canonical platform URLs are restricted to `https://pinterest.com` and `https://www.pinterest.com`, without credentials, queries or fragments. Short links, regional redirect URLs, unrelated hosts and ambiguous board paths are rejected. Host/path policy remains deliberately narrow until live acceptance proves another form necessary.

The selectors identify: the signed-in account link; profile visibility; editor, upload input/readiness, title, description, link and composer account; board menu/options/selected canonical link; board owner, visibility and collaboration state on the exact board URL; both AI controls; immediate publication timing; final Publish; this click's success/result link; and the exact Pin article, author, board, title, description, destination, video, published state and visibility. State labels must come from readable current UI evidence. AI controls must be native checkboxes or expose `aria-checked="true|false"`. No guessed selectors or fallback clicks can reach Publish. Preparation controls are checked for the final Publish element, its click area, associated HTML labels and form submission before they are clicked.

Select an existing board you own. Collaborative boards are outside v1. `--visibility` asserts the board's current state; it never changes board/profile settings. Public publication also requires a public profile. A private board is visible to its owner and anyone invited, according to [Pinterest's private-board help](https://help.pinterest.com/en/article/secret-boards). [Profile visibility also controls access to boards and Pins](https://help.pinterest.com/en/article/make-your-profile-private).

```sh
uv run pinterest-publish accept-ui --account caribbeanawesome \
  --ui-contract .local/ui-contract.json --video /absolute/path/video.mp4 \
  --board-url https://www.pinterest.com/caribbeanawesome/caribbean-awesome-videos/ \
  --visibility public --title-file title.txt --description-file description.txt \
  --ai-modified yes --ai-generated-person no
```

This records a private screenshot, its SHA-256, adapter revision, runtime and browser build. It never calls `submit`. Publication rechecks account, exact board ownership and visibility, accepted upload bytes/readiness, text/link, AI state, and immediate timing; acceptance is invalidated when the runtime/adapter evidence is incompatible. Unknown or missing UI evidence stops before the submission boundary. Record selectors for post confirmation from a previously inspected real video Pin before activating publication. A preflight alone cannot demonstrate the final success surface or prove a live publication.

### Recorded Camoufox rehearsal

The recorded live contract uses schema `1.1.0` with `scope: "pre-submit"`. It checks the exact signed-in topbar identity, canonical board page and public label, expected sole collaborator UI, selected editor board name, exact Draft.js text, destination, and both AI booleans. Title, description and link are entered serially; a changed field waits for the new sidebar draft's successful ordinary UI save and a drafts GET initiated after that save completed. An unchanged field reuses an already fresh matching snapshot, including an omitted empty link. Requests are ordered when issued and compared using [Playwright's browser request timings](https://playwright.dev/python/docs/api/class-request#request-timing), so delayed Python JSON processing and late responses to earlier GETs cannot establish freshness. The editor re-renders while Pinterest finishes with the uploaded video and discards field text that is not saved by then, so a field whose save does not arrive, and whose text is no longer in the control, is entered again, up to three attempts; a control the same re-render replaced under an action in progress is also that field again. Text that stands in the control and is still not saved fails as `TEXT_NOT_SAVED`, and a control that never steadies as `TEXT_NOT_ENTERED`. No publisher calls to Pinterest's internal API are made. Pinterest removes the file input after upload, so the adapter hashes the actual blob video preview against the private copied file. The new sidebar draft, which Pinterest creates only once it has taken the whole file, is waited for on the upload's own deadline rather than the 60 seconds a control is given. Every preparation click uses the same guard against the final Publish control and form submission. A text field is proved against that guard and then clicked by the mouse, as a person clicks it, with the page's own `scrollIntoView` rather than the driver's scroll, which waits for two still animation frames that an editor busy with a large upload does not always produce; menus and switches keep the driver's click. Pinterest also stops answering page scripts for minutes while it works through such an upload, so every field waits for a trivial script to answer promptly before it is entered, and an editor that never answers fails as `EDITOR_BUSY`.

For the existing Word quiz package, use the already prepared `video-small.mp4`; the master exceeds Pinterest's web-editor limit. The [source package README](../content/word-quiz-a-miniature/README.md) documents the assets; `metadata.json` provides the exact Pinterest text and `cover.jpg` is its candidate cover. Cover editing is outside this CLI's scope. The existing public Pin is <https://www.pinterest.com/pin/1085297210239623903/>; do not publish it again.

```sh
uv run pinterest-publish accept-ui --account caribbeanawesome \
  --ui-contract examples/caribbeanawesome.pre-submit.json \
  --video /absolute/path/video-small.mp4 \
  --metadata-file ../content/word-quiz-a-miniature/metadata.json \
  --board-url https://www.pinterest.com/caribbeanawesome/caribbean-awesome-videos/ \
  --visibility public --link https://www.youtube.com/shorts/wZqnYESB3Us \
  --ai-modified yes --ai-generated-person no
```

**Live publication:** schema `1.2.0` verifies the selected fresh draft ID and a final GET issued after the last successful save, including the exact board ID and `scheduled_ts: null`. After the only Publish click, the browser's successful `/v3/storypins/` create response must contain one numeric Pin ID and Pinterest must successfully delete that exact active draft. The adapter then verifies the resulting Pin's content on the owned board and in a clean guest browser. The private `publish-response-shapes.jsonl` records only paths, statuses, result keys and public Pin IDs; it never records request bodies or credentials. A missing or ambiguous response stays `uncertain`, with no second Publish.

The 2026-10-08 board audit found exactly one public Word quiz Pin (<https://www.pinterest.com/pin/1085297210239623903/>) and one public Key West Pin (<https://www.pinterest.com/pin/1085297210239730900/>). Their authenticated detail pages show the approved title, normalized description, matching YouTube destination, AI label and playable video. Public guest access verifies visibility; the guest UI does not provide literal Published/Public status labels. Existing Pins are never treated as a causal result for another request.

### Publish

[Official organic Pin specs](https://help.pinterest.com/en/article/review-pin-specs), checked 2026-10-06, allow MP4/M4V with H.264/H.265 and 4–300 seconds, a title up to 100 characters and a description up to 800. Full-screen video is recommended at 9:16 or 1080×1920; other ratios are supported. The CLI validates actual copied container/codec/duration/dimensions with ffprobe. It does not transcode or trim. A live web-editor rejection observed 2026-10-06 stated that videos cannot exceed **200 MB**; this CLI conservatively limits both source and copied bytes to **200,000,000**. The help page's 20 MB limit is for images.

Manual text files are UTF-8 and read exactly, preserving spaces and line endings. Both are required; empty or oversized text fails before the browser opens. An optional `--link` is a separate HTTPS destination and is never a media source. Without it the editor's destination field must be empty. Both AI flags require explicit `yes|no`; an AI-generated person requires `--ai-modified yes`. [Pinterest's creation guide](https://help.pinterest.com/en/article/create-a-pin-from-an-image-or-video) describes the two AI disclosures and Publish later; this CLI requires immediate publication.

```sh
uv run pinterest-publish publish --account caribbeanawesome --request-id pin-20261006-001 \
  --video /absolute/path/video.mp4 \
  --board-url https://www.pinterest.com/caribbeanawesome/caribbean-awesome-videos/ \
  --visibility public --title-file title.txt --description-file description.txt \
  --ai-modified yes --ai-generated-person no
uv run pinterest-publish status --account caribbeanawesome --request-id pin-20261006-001
```

Photo Pins, batches, board creation/settings changes, cover editing, product/topic tags, scheduling, URL media, ads, generation and an HTTP service for publishing are outside v1. Unsupported required editor choices stop the request.

### Editorial metadata

Use `--metadata-file` instead of **both** manual files. The complete envelope must have `schema_version: "2.0.0"` and all ten platform blocks. `metadata-automation` 0.2.0 is pinned by commit `994ecce4c904c9c1a7f5de9086ef2a9785c25efa`; its own packaged schema and `validate` check the entire input before selecting `platforms.pinterest.title` and `.description`. Schema v1, flat Pinterest objects, unknown versions, extra fields, missing other platforms and mixed sources fail before the browser. No remote `$ref` is loaded from input. Description already includes its hashtags; the publisher does not append the `hashtags` array. Account, video, request ID, board, visibility, link and AI flags remain explicit CLI parameters.

```sh
uv run pinterest-publish publish --account caribbeanawesome --request-id pin-20261006-002 \
  --video /absolute/path/video.mp4 --metadata-file metadata-v2.json \
  --board-url https://www.pinterest.com/caribbeanawesome/caribbean-awesome-videos/ \
  --visibility public --ai-modified yes --ai-generated-person no
```

### Results and recovery

Every command, including help, version and parser errors, writes exactly one JSON object on one stdout line. Diagnostics use stderr, where Playwright may also print `Task exception was never retrieved ... Error('Target closed')` for its own observed responses once the browser closes; that teardown noise is not a result and the single stdout line is. `publish`, `status` and `reconcile` results contain `platform: "pinterest"`, `account`, `request_id`, `status`, `post_url`, and `error: {code,message}|null`. `login` reports `authenticated`; `accounts list` reports `ok` plus alias/profile identities without session data.

| Exit | Publication result |
| --- | --- |
| 0 | Confirmed or cached `published`. |
| 2 | Invalid input/media, ID conflict, wrong/unknown account, login required, board/visibility/AI/text mismatch. |
| 3 | Technical failure, busy profile, absent browser/runtime or unverified/changed UI before submission. |
| 4 | New or saved `uncertain` after the submission boundary; no automatic retry. |

`status` is read-only: 0 for an existing row in any state, 2 for a missing/invalid account/request pair. It reports a crashed `submitting` row as `uncertain` without mutating the journal. Successful login/list/acceptance return 0; their input failures return 2 and technical failures 3.

SQLite has unique `(account, request_id)` keys and `preparing`, `submitting`, `published`, `uncertain`, `failed` states. The fingerprint includes the resolved source path, private uploaded video SHA-256, exact text, canonical board, visibility, destination and both AI flags. A failed request can retry only with the original arguments and bytes. Cached published/uncertain outcomes compare original normalized arguments and return without reading video bytes, opening a browser, or submitting again.

A FULL synchronous SQLite transaction commits `submitting` **before the sole Publish click**. Any interruption, timeout, processing state or ambiguous confirmation afterward becomes `uncertain`. There is no second click or automatic retry. The live schema binds the sole click to one successful Story Pin create ID and the successful deletion of that exact active draft; the generic schema uses its recorded success surface. The resulting URL must be absent from all pre-click links. The specific Pin must match its account, board membership, complete text/link, AI label and playable video. A public Pin is additionally inspected in a clean unauthenticated browser profile. Unrelated same-caption Pins and profile differences cannot identify this click. `post_url` is saved only after causal confirmation or explicit manual reconciliation.

For `uncertain`, inspect the original Pin in Pinterest and compare its account, board, video, exact text/link, visibility and AI disclosures with the journal. Do not use a new request ID to bypass uncertainty. Then explicitly attest the match; reconciliation opens only the exact Pin and checks it without uploading or opening the editor:

```sh
uv run pinterest-publish reconcile --account caribbeanawesome --request-id pin-20261006-001 \
  --post-url https://www.pinterest.com/pin/123456789/ --confirm-matching-pin
```

The supplied URL cannot replace a different saved URL. Reconciliation failure leaves the request uncertain. Browser checks cannot establish the original video bytes from Pinterest's transcoded playback; the explicit manual video comparison is required.

For another process, invoke the executable with an argument list and parse its single stdout line; use the process return code alongside the JSON:

```python
import json
import subprocess

completed = subprocess.run([
    "/absolute/path/pinterest-automation/.venv/bin/pinterest-publish",
    "status", "--state-dir", "/absolute/path/pinterest-automation/.local",
    "--account", "caribbeanawesome", "--request-id", "pin-20261006-001",
], capture_output=True, text=True)
result = json.loads(completed.stdout)
```

### Local data and verification

`.local/` is excluded from Git. The state root, profiles, request directories and diagnostic directories use 0700; media snapshots, fingerprints, screenshots and journal use 0600. Cookie/storage state, passwords, full DOM and publication text are not written to ordinary logs. The private SQLite journal necessarily stores exact request text for idempotency. Failure screenshots may contain private UI. Keep profiles/fingerprints backed up together and never delete the journal to bypass an uncertain request. Remove diagnostic PNGs and obsolete private upload directories manually when no command is running and request recovery is complete; retain the journal and account bindings. Acceptance's temporary upload is removed after its rehearsal.

```sh
CAMOUFOX_EXECUTABLE_PATH=/absolute/path/to/paired/camoufox \
  uv run --group dev pytest -q
```

Unit checks cover one-line JSON/codes, metadata v2 validation, video/text boundaries, snapshots/source mutation, locks, binding collisions, cookie import/rollback, pre-submit scope rejection, saved-text request ordering, durable transitions, cached outcomes and manual reconciliation. Controlled Camoufox pages intercept every browser request and cover preflight without Publish, the generic one-click journal, account/board/visibility/AI/text/upload/timing mismatches, unsafe preparation selectors, ambiguous results, guest readability and rejection of unbound Pin navigation. Without the explicit paired executable, controlled browser tests are skipped. The 2026-10-08 live Camoufox run verified the active draft and final saved state, then made one Publish click. Pinterest returned a successful Story Pin create and active-draft delete; the earlier response matcher missed that shape, so the durable request stayed uncertain pending exact Pin reconciliation. Future accepted rehearsals delete their own new drafts after recording evidence, preventing another accumulation of sidebar drafts.
