# Browser Agent

An **AI browser agent** built with Python, Playwright, and LLM tool/function
calling. The LLM decides the next browser action on every step; the runtime
only executes the chosen tool, enforces a security layer for irreversible
actions, and keeps the human user in the loop for logins, captchas, and
final confirmations.

The agent is **generic by design** — no site-specific selectors, paths,
or scripted flows are baked in. The same agent loop handles email triage,
food ordering, job applications, and arbitrary other browser tasks.

## Highlights

- **AI-driven**: by default the LLM picks the next tool on every step
  (`AGENT_MODE=hybrid`). Local heuristics are off and only kick in for
  trivial dev shortcuts when `ENABLE_LOCAL_HEURISTICS=true`.
- **Persistent browser session** (`./user-data`) — manual logins survive
  between runs.
- **Compact observation, never raw HTML** — URL, title, visible text, and
  a deduplicated interactive-element list with id / text / label / href /
  role / type / checked / selected. Passwords, secrets, cookies, and
  card data are filtered out. Promo / overlay / sticky-banner elements
  are filtered out so they don't distract the LLM.
- **Security layer** — every potentially destructive action (delete /
  spam / send / submit / order / pay / apply / publish) is intercepted
  and confirmed in the terminal before it runs.
- **`ask_user` continues the loop** — if the LLM needs the human to log
  in, solve a captcha, or make a real-world choice, it asks via the
  terminal and the loop resumes once the user replies.
- **Anti-loop guards** — hard-block on repeated identical tool calls,
  per-element dead-end detection, forced scroll after a block, and a
  proactive "you already extracted this text, use finish" hint that
  surfaces when models get stuck on `extract_text`.
- **No hardcoded site flows or selectors.**

## Requirements

- Python 3.11+ (tested on 3.14)
- Windows / macOS / Linux
- An LLM API key. Either:
  - **OpenAI** — fully implemented native tool-calling provider, or
  - **Z.AI (GLM-4.6)** via the OpenAI-compatible API at `api.z.ai`, or
  - Any **OpenAI-compatible proxy** (e.g. ProxyAPI, OpenRouter) — point
    `ZAI_BASE_URL` at the proxy, or
  - **Anthropic** — minimal tool-use implementation, see Limitations.

## Installation

```bash
cd browser-agent
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
# source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## Configuration

Copy `.env.example` to `.env` and fill in keys.

```env
AGENT_MODE=hybrid
ALLOW_LLM=true
ENABLE_LOCAL_HEURISTICS=false

LLM_PROVIDER=zai
ZAI_API_KEY=...
ZAI_BASE_URL=https://api.z.ai/api/paas/v4
ZAI_MODEL=glm-4.6

OPENAI_API_KEY=
OPENAI_MODEL=gpt-4.1-mini

MAX_STEPS=25
MAX_ELEMENTS=40
MAX_VISIBLE_TEXT_CHARS=2500
MAX_ELEMENT_TEXT_CHARS=160

HEADLESS=false
VERBOSE_OBSERVATION=false
```

Run with OpenAI directly:

```env
LLM_PROVIDER=openai
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4.1-mini
```

Run with an OpenAI-compatible proxy (ProxyAPI / OpenRouter):

```env
LLM_PROVIDER=zai
ZAI_API_KEY=<proxy api key>
ZAI_BASE_URL=https://api.proxyapi.ru/openai/v1   # or https://openrouter.ai/api/v1
ZAI_MODEL=gpt-4.1-mini
```

## Run

```bash
python -m browser_agent.main
```

A visible Chromium window opens with a persistent profile in `./user-data`.
Type tasks at the terminal prompt; type `exit` to quit. The browser stays
open between tasks so manual logins persist.

## How this maps to assignment examples

The agent has no scripted solver for any specific site. Each example
below is solved through the same generic toolset — `observe_page`,
`navigate`, `click_element`, `type_text`, `extract_text`, `scroll`,
`ask_user`, `finish` — driven by the LLM, with the security layer
gating irreversible actions.

### A. Email — read recent messages and delete spam

1. Navigate to the user's mail provider.
2. If not logged in, `ask_user("Please log in, then press Enter")`.
3. `observe_page` to find inbox rows or `extract_text` for previews.
4. Decide spam vs. legitimate based on visible signals.
5. To delete or mark-as-spam, click the corresponding control. The
   security layer detects keywords (`удалить`, `delete`, `спам`,
   `spam`, `очистить`) and asks the human user `Confirm? y/N`.
6. Finish with a recap of what was reviewed.

Deletion / spam-marking always goes through security confirmation.

### B. Food ordering — prepare an order, stop before payment

1. Navigate to the delivery service. User logs in if asked.
2. Search/browse via `type_text` + `click_element` generically.
3. Add items to cart through visible "+/Добавить" controls.
4. Walk to checkout, fill address / contact fields if requested.
5. **Stop at the final irreversible step.** Buttons like "Заказать",
   "Оформить заказ", "Pay" trigger the security layer. If denied,
   the agent finishes with a recap of the prepared cart.

Final checkout / payment is never executed without user confirmation.

### C. Job search — review profile, find vacancies, draft applications

1. Open the user's profile / CV page and `extract_text` to read it.
2. Navigate to the job board. User logs in if needed.
3. Search vacancies through a URL or the search input.
4. Open each interesting vacancy, `extract_text` its requirements.
5. For matching vacancies, fill the form and draft a cover letter.
6. **Stop before sending.** "Apply", "Откликнуться",
   "Send application" trigger the security layer.

Sending applications always requires user confirmation.

## Architecture

```
browser_agent/
  agent/
    loop.py              # autonomous control loop (LLM-driven)
    prompts.py           # system prompt
    tools.py             # tool schemas + dispatcher + validation
    memory.py            # compact memory + user_response log
    security.py          # RU/EN keyword catalog + confirmation prompt
    local_heuristics.py  # OPT-IN trivial shortcuts (off by default)
    url_utils.py         # extract_url_from_task, urls_match
  browser/
    browser.py           # Playwright persistent browser manager
    observe.py           # compact observation (no raw HTML, overlay-filtered)
    actions.py           # browser actions, structured errors
    element_registry.py  # opaque ids -> internal selectors,
                         #   with text/label drift detection
  llm/
    client.py            # provider interface
    openai_client.py     # OpenAI native tool calling
    zai_client.py        # Z.AI / OpenAI-compatible (ProxyAPI, OpenRouter, ...)
    anthropic_client.py  # minimal Anthropic tool-use
  utils/
    logger.py
    truncate.py
  main.py
```

## Agent loop in detail

Every step:

1. **`observe_page`** — refresh the compact observation.
2. **URL bootstrap** (deterministic, one-shot) — if the task contains
   a URL and the current page doesn't match, navigate there once.
3. *(optional)* Local heuristic shortcut — only when
   `ENABLE_LOCAL_HEURISTICS=true`. Off by default.
4. **Forced scroll** if the previous step was hard-blocked.
5. **LLM** receives the system prompt, the user task, compact memory,
   the compact observation, and a separate user message with **anti-loop
   reminders** (when relevant). It returns one tool call.
6. **Anti-loop guards** intercept:
   - exact-repeat tool calls (3rd identical call blocked, or 2nd for
     `reload`/`wait`),
   - clicks on `element_id` values that already led to a dead-end,
   - clicks on blacklisted ids,
   - `extract_text` after a previous successful `extract_text` without
     any intervening click/navigate (proactive "use finish" hint).
7. **Security layer** intercepts destructive tool calls and asks the
   terminal user `Confirm? y/N`. On `n`, the LLM gets a `denied=True`
   result and adapts.
8. **Tool executes**; the result is added to memory. `ask_user`
   pauses for the human reply and then **continues** the loop.
9. **Loop ends** only on `finish`, on `max_steps`, or on a hard error.

## Security layer

Detected on tool names that can change page state (`click_element`,
`press_key`, `type_text`, `select_option`).

Russian keywords: `удалить`, `удали`, `удаление`, `в корзину`, `спам`,
`пометить как спам`, `отправить`, `отправь`, `откликнуться`, `отклик`,
`сопроводительное письмо`, `заказать`, `оформи заказ`, `оформить заказ`,
`оплатить`, `оплата`, `купить`, `подтвердить`, `опубликовать`.

English keywords: `delete`, `remove`, `trash`, `spam`, `mark as spam`,
`send`, `submit`, `apply`, `send application`, `order`, `checkout`,
`pay`, `buy`, `confirm`, `publish`, `post`, `place order`.

The check looks at the targeted element's text / label / role / href /
tag plus a narrow slice of the page title — not at the full visible
text — so unrelated copy on the page does not produce false positives.

On a match the runtime prints

```
Agent wants to perform potentially destructive action: <tool> <args> (element: ...)
Confirm? y/N
```

and waits for stdin.

## Compact observation

Sent to the LLM:

- `url`, `title`, `visible_text` (truncated to `MAX_VISIBLE_TEXT_CHARS`)
- `interactive_elements`: each item has `id` (opaque), `tag`, `role`,
  `text`, `label`, `placeholder`, `href` (for links), `type`,
  `disabled`, `checked`, `selected`, and a non-secret `value` if any.
- `form_fields`: a filtered subset of the above for inputs / selects.
- `elements_count`.

**Never sent**: raw HTML, CSS selectors, cookies, localStorage, password
field values, fields whose name / label matches `password` / `cvv` /
`cvc` / `card_number` / `secret` / `token` / `api_key`.

**Filtered out**: elements inside known overlay/promo containers
(side-sheets, sticky banners, cookie consent, ad widgets, floating
CTAs). Numeric-only counters and label-less icon buttons are
deprioritized so real action buttons surface first.

## Provider status (honest)

- **OpenAI** — fully implemented with native tool calling
  (`tool_choice="required"`).
- **Z.AI (GLM-4.6)** — supported through the OpenAI-compatible API at
  `https://api.z.ai/api/paas/v4`. The same client class also works
  with any other OpenAI-compatible endpoint by setting `ZAI_BASE_URL`
  — tested with **ProxyAPI** (`api.proxyapi.ru/openai/v1`) and
  **OpenRouter** (`openrouter.ai/api/v1`).
- **Anthropic** — minimal tool-use implementation included for
  completeness. If your assignment strictly requires OpenAI or
  Anthropic, set `LLM_PROVIDER=openai` or `LLM_PROVIDER=anthropic`
  and provide the matching API key.

## Limitations

- CAPTCHA and 2FA require human intervention. The agent calls
  `ask_user` and resumes after the user solves them in the open
  browser window.
- Heavily JS-driven sites with shadow DOM or dynamic re-renders may
  require additional observation work — the element registry detects
  text/label drift and warns the LLM, which can re-`observe_page`.
- Some sites block automated browsers at the login layer (Google,
  for example, will refuse `accounts.google.com` sign-in from
  Chrome-for-Testing). For those, a public/share-link entry point
  or a different provider is the workaround. Already-authenticated
  sessions saved in `./user-data` continue to work.
- The Anthropic provider is implemented at a basic level only; OpenAI
  and Z.AI / OpenAI-compatible proxies are the recommended providers.
- No site-specific flows are used. There are no scripted solvers for
  Yandex Mail, hh.ru, or any food-delivery service.
- The agent does not bypass authentication, paywalls, or anti-bot
  measures.
- Reasoning quality is bounded by the LLM. Weaker models may need
  more explicit task formulations (e.g. "после ОДНОГО клика — finish")
  to avoid loops on complex pages.

## Tests

```bash
python -m unittest discover -s tests -v
```

Covers the URL bootstrap helpers and the security keyword catalog
(verifies every required RU and EN keyword is present and that the
detection fires on realistic observations).

## Manual demo

See `manual_test_plan.md` for the demo script that exercises all three
assignment scenarios — email read+delete, food ordering with stop
before payment, job search with security on application send.

## Repo hygiene

`.env`, `user-data/`, `__pycache__/`, `.venv/`, `.pytest_cache/` are
ignored by `.gitignore`. Never commit API keys, cookies, or browser
profiles.
