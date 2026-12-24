# API of Glossary translation studio

Create a key on the account page and send it as `Authorization: Bearer <key>`. Errors have a `code` and a `message` that can be shown to people. A running service describes every field at `/docs`.

| Status | Meaning |
|---|---|
| 202 | Accepted; the result follows in the background |
| 401, 403 | Not signed in, or not allowed |
| 402 | A limit of the plan is reached |
| 404 | Not found, also for things of other customers |
| 409 | Somebody else changed it first |
| 422 | The input cannot be used; the message says why |
| 429 | Too many requests; `Retry-After` says how long to wait |

## Glossary translation studio

| Route | What it does |
|---|---|
| `GET /api/v1/glossary-translation-studio/projects` | List Projects |
| `POST /api/v1/glossary-translation-studio/projects` | One pair of languages with its glossary, translation memory and documents. |
| `POST /api/v1/glossary-translation-studio/projects/sample` | A project of an invented bank, to try the product with. |
| `GET /api/v1/glossary-translation-studio/projects/{project_id}` | Get Project |
| `DELETE /api/v1/glossary-translation-studio/projects/{project_id}` | Delete Project |
| `GET /api/v1/glossary-translation-studio/projects/{project_id}/terms` | List Terms |
| `PUT /api/v1/glossary-translation-studio/projects/{project_id}/terms` | Adds a term, or replaces the one with the same source. |
| `POST /api/v1/glossary-translation-studio/projects/{project_id}/glossary` | CSV with the columns source, target, forbidden (separated by ;) and note. |
| `DELETE /api/v1/glossary-translation-studio/projects/{project_id}/terms/{term_id}` | Delete Term |
| `GET /api/v1/glossary-translation-studio/projects/{project_id}/figures` | Get Figures |
| `POST /api/v1/glossary-translation-studio/projects/{project_id}/figures` | Works out the quality figures again. Read them until `status` is no longer `working`. |
| `GET /api/v1/glossary-translation-studio/projects/{project_id}/memory` | List Memory |
| `GET /api/v1/glossary-translation-studio/projects/{project_id}/memory/search` | Similar text at once, and similar meaning as soon as the text has an embedding. |
| `DELETE /api/v1/glossary-translation-studio/projects/{project_id}/memory/{entry_id}` | Delete Entry |
| `POST /api/v1/glossary-translation-studio/projects/{project_id}/tmx` | Runs in the background. Read the project until `import_status` is no longer `working`. |
| `GET /api/v1/glossary-translation-studio/projects/{project_id}/tmx` | The whole memory as a TMX 1.4 file for other translation tools. |
| `GET /api/v1/glossary-translation-studio/projects/{project_id}/documents` | List Documents |
| `POST /api/v1/glossary-translation-studio/projects/{project_id}/documents` | Plain text. It is split into sentences, and the export keeps its layout. |
| `GET /api/v1/glossary-translation-studio/documents/{document_id}` | Get Document |
| `DELETE /api/v1/glossary-translation-studio/documents/{document_id}` | Approved translations stay in the memory. |
| `POST /api/v1/glossary-translation-studio/documents/{document_id}/fill` | Puts the best match of the memory into each empty segment. People still submit and approve them. |
| `POST /api/v1/glossary-translation-studio/documents/{document_id}/draft` | The AI drafts empty segments. Drafts that fail a check are listed in `task_result`, not stored. |
| `GET /api/v1/glossary-translation-studio/documents/{document_id}/export` | The translated text in the original layout. Refused while segments are not approved, unless you allow it: segments without a translation then keep the source text. |
| `GET /api/v1/glossary-translation-studio/documents/{document_id}/segments` | List Segments |
| `GET /api/v1/glossary-translation-studio/segments/{segment_id}/suggestions` | Earlier translations of similar sentences. |
| `GET /api/v1/glossary-translation-studio/segments/{segment_id}/history` | The last 100 changes, the newest first. |
| `PUT /api/v1/glossary-translation-studio/segments/{segment_id}` | Saves a translation as a draft, also when it was approved before. |
| `POST /api/v1/glossary-translation-studio/segments/{segment_id}/submit` | Asks for a review. Only a person can: text that a program wrote then counts as theirs. |
| `POST /api/v1/glossary-translation-studio/segments/{segment_id}/approve` | Stores the translation in the memory. The reviewer must be a person who did not edit it last. |
| `POST /api/v1/glossary-translation-studio/segments/{segment_id}/request-changes` | Sends a segment back with a comment. The same people can do this as can approve it. |

## Sign in

| Route | What it does |
|---|---|
| `POST /api/v1/auth/register` | Create an account and an organization. Always answers the same, also when the address is known. |
| `POST /api/v1/auth/verify` | Confirm an email address with the token from the message. |
| `POST /api/v1/auth/login` | Sign in and get the session cookie. |
| `POST /api/v1/auth/logout` | End this session. |
| `POST /api/v1/auth/request-reset` | Send a link for a new password, if the account exists. |
| `POST /api/v1/auth/reset` | Choose a new password with the token from the message. Ends every session. |
| `POST /api/v1/auth/accept-invitation` | Join an organization with the token from the invitation. |

## Account

| Route | What it does |
|---|---|
| `GET /api/v1/account/me` | Who is signed in, and for which organization. |
| `GET /api/v1/account/members` | The people in your organization. |
| `POST /api/v1/account/invitations` | Invite somebody by email. Needs the admin role. |
| `DELETE /api/v1/account/members/{user_id}` | Remove somebody from your organization. Needs the admin role. |
| `GET /api/v1/account/api-keys` | Your organization's API keys, without the keys themselves. |
| `POST /api/v1/account/api-keys` | Create a key for your own programs. It is shown only once. |
| `DELETE /api/v1/account/api-keys/{key_id}` | Make a key useless at once. |
| `GET /api/v1/account/ai-usage` | AI cost of your organization this month, and its limit. |
| `GET /api/v1/account/history` | The latest 100 changes to members, keys and plan. |
| `GET /api/v1/products` | The products of this service. |
