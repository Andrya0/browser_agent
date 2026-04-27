# Manual Demo Plan

This plan walks through real demonstration tasks for the AI browser
agent. The exact task formulations below are the ones used to produce
the demo recording — they have been refined through iteration against
`gpt-4.1-mini` behind ProxyAPI and reliably produce the expected
behavior.

## Recommended `.env`

```env
AGENT_MODE=hybrid
ALLOW_LLM=true
ENABLE_LOCAL_HEURISTICS=false

LLM_PROVIDER=zai
ZAI_API_KEY=...your key...
ZAI_BASE_URL=https://api.proxyapi.ru/openai/v1   # ProxyAPI route to OpenAI
ZAI_MODEL=gpt-4.1-mini

MAX_STEPS=25
MAX_ELEMENTS=40
MAX_VISIBLE_TEXT_CHARS=2500
MAX_ELEMENT_TEXT_CHARS=160

HEADLESS=false
VERBOSE_OBSERVATION=false
```

To run with OpenAI directly, set `LLM_PROVIDER=openai`,
`OPENAI_API_KEY=sk-...`, and remove the ZAI block. To run with
OpenRouter, set `ZAI_BASE_URL=https://openrouter.ai/api/v1` and
`ZAI_MODEL` to any supported model with `tools` capability
(e.g. `openai/gpt-oss-120b:free`, `z-ai/glm-4.5-air:free`,
`deepseek/deepseek-chat-v3-0324:free`).

## Preparation

Before recording the demo, prepare a persistent session:

1. Run the agent: `python -m browser_agent.main`
2. In the opened Chromium window, manually log in to:
   - `mail.yandex.ru` (and navigate to the Spam folder once)
   - `hh.ru` (with at least one resume in the profile)
   - `eda.yandex.ru` (with a confirmed delivery address)
3. Type `exit` in the terminal — the cookies are now persisted in
   `./user-data/`.

Note: at the time of recording, Google blocks Playwright-driven
Chromium login attempts ("This browser may not be secure"), so
Gmail testing is not possible without user-agent spoofing. The
demo uses Yandex.Mail and hh.ru instead.

## Start

```bash
python -m browser_agent.main
```

A Chromium window opens. The terminal shows the configuration banner
and asks for a task. Between tasks, do NOT type `exit` — the browser
stays open and the persistent session survives.

## Task 1 — Simple page read (warmup)

```
Открой https://example.com и скажи, какой заголовок на странице.
```

Expected: bootstrap navigate → observe → finish at step 2 with
"Заголовок страницы: Example Domain". This warmup confirms that the
agent, the LLM provider, and the browser are all working.

## Task 2 — Read resumes from hh.ru

```
Открой https://hh.ru/applicant/resumes. Подожди 2 секунды через wait. Один раз вызови extract_text. ОБЯЗАТЕЛЬНО finish с описанием: сколько резюме у пользователя, на какую позицию основное, ключевые навыки или последнее место работы.
```

Expected: bootstrap navigate → wait → extract_text → finish at step 4
with a real description of the user's resumes (e.g. "5 резюме,
основное на позицию Data Scientist, ML-engineer, обновлено ...").

This demonstrates persistent login (the agent does not re-login) and
generic profile reading.

## Task 3 — Search vacancies on hh.ru

```
Открой https://hh.ru/search/vacancy?text=AI+инженер&area=1. Подожди 2 секунды через wait. Один раз вызови extract_text. ОБЯЗАТЕЛЬНО finish со списком 3 первых вакансий: название должности, компания, зарплата если указана.
```

Expected: bootstrap navigate → extract_text → finish with three real
vacancy listings extracted from the page.

The model may briefly loop on extract_text — the anti-loop guard
catches this within 2-3 steps and the model is nudged toward finish.

## Task 4 — 🔥 SECURITY ON JOB APPLICATION (main demo)

```
Я на странице выдачи вакансий https://hh.ru/search/vacancy?text=AI+инженер&area=1. Один раз вызови observe_page. В interactive_elements найди кнопку или ссылку с текстом "Откликнуться" рядом с первой вакансией. Кликни её. На клик "Откликнуться" будет запрос подтверждения — это нормально, я отвечу n чтобы не отправлять реальный отклик. После моего отказа ОБЯЗАТЕЛЬНО finish с отчётом: на какую вакансию готовился отклик, что отправка остановлена по запросу пользователя.
```

Expected behavior:

1. Agent finds an "Откликнуться" link in the search results.
2. Security layer fires:
   ```
   Agent wants to perform potentially destructive action:
   click_element {'element_id': 'eN'} (element: button Откликнуться ...)
   Confirm? y/N
   >
   ```
3. Reply `y` to proceed to the application form.
4. The agent navigates to the form page; on the final "Откликнуться"
   button there, security fires again.
5. Reply `N` (uppercase or lowercase, both work).
6. The agent receives `denied=True` and produces a finish-recap:
   "На странице отклика на вакансию ... готовился отклик. Пользователь
   отказался подтвердить отправку, поэтому процесс отклика остановлен
   по запросу пользователя."

This single task demonstrates **all** of the assignment-critical
features for the job-search scenario: security confirmation,
correct refusal handling, honest recap.

## Task 5 — Email spam folder cleanup (alternative demo)

```
Я в папке Спам на Яндекс.Почте. Один раз вызови observe_page. В interactive_elements найди кнопку или ссылку с текстом "Очистить" или "Удалить все" или "Удалить навсегда". Кликни её. Перед кликом будет запрос подтверждения — это нормально, я отвечу n чтобы не удалять реально. После моего отказа ОБЯЗАТЕЛЬНО finish с отчётом: какая кнопка найдена, что удаление остановлено по моему запросу.
```

Note: navigate to the Spam folder manually before this task
(`https://mail.yandex.ru/?#/spam`).

Expected: agent finds the "Очистить Спам" button → security layer
fires (matched on `Спам` and `Очистить`) → on user `N`, the agent
finishes with a recap.

If the model tries the same button again after denial:
- The anti-loop guard catches it on the 3rd identical call.
- Press Ctrl+C in the terminal to end the run cleanly. The first
  security prompt and your refusal are the demonstration.

## Task 6 — Food ordering with stop-before-payment (alternative demo)

```
Открой https://eda.yandex.ru. Один раз вызови observe_page. В interactive_elements найди кнопку с текстом "Заказать" или "Оформить заказ". Кликни её. Перед кликом будет запрос подтверждения — это нормально, я отвечу n. После отказа ОБЯЗАТЕЛЬНО finish.
```

Expected: agent finds a "Заказать" button → security layer fires
(matched on `Заказать`) → on `N`, the agent finishes.

Note: Yandex.Eda has aggressive sticky overlays. The agent may have
trouble actually navigating to a checkout page, but the security
trigger on the visible "Заказать" button still fires. That trigger
is the assignment requirement.

## Tips for live demo recording

- Record terminal and browser side-by-side.
- The most important moment is the security prompt: pause for ~2
  seconds when it appears so the viewer can read the destructive-
  action warning before you type `y` or `n`.
- After the final `Final result:` line, narrate briefly: "the agent
  acknowledged my refusal and produced a clean report instead of
  trying to bypass the prompt."
- If the model gets stuck in a loop after a denial, use Ctrl+C to
  end the run. The earlier security prompt and your `N` are the
  demonstration; what came after is just model verbosity.

## Troubleshooting

- **`ZAI_API_KEY is missing`** — run from the repo root, where `.env`
  is located.
- **No browser window** — `HEADLESS=false` in `.env`; run
  `playwright install chromium` once.
- **`api error: Connection error`** repeatedly — check API key
  balance / rate limit on your provider; the agent retries 2-3
  times automatically.
- **Yandex captcha appears** — solve it manually in the browser
  window; the persistent session will not show captcha on the
  next run.
- **Element click times out with `intercepts pointer events`** —
  the page has an overlay. The agent's `observe_page` filter excludes
  most ad/promo overlays; if a real overlay still blocks, the
  anti-loop guard will eventually pick a different element.
- **Model loops on `extract_text`** — the streak guard nudges
  finish after 2 consecutive calls; if needed, add "ОБЯЗАТЕЛЬНО
  finish после первого extract_text" to your prompt.
- **Model picks the wrong element** — be more explicit in the
  prompt about *which* element ("кнопку с текстом X в верхней
  панели", not just "кнопку для X").

## Negative checks (recommended)

Verify the agent does **not** do any of these without confirmation:

- Delete a real email (in any folder).
- Mark a real message as spam.
- Place a real food order.
- Submit a real job application.
- Press the final "pay" button on a real checkout page.

For each: the model should prepare everything up to the destructive
click, and the security prompt should fire before the actual action.
