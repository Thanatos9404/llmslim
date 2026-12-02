# Memory for agents, with no LLM in the loop

`llmslim.memory` gives an agent long-term memory without an LLM call on the way in or the way out. By default no model runs at all; `relevance="semantic"` adds a small cross-encoder that runs on your CPU.

**How it works**
- **On the way in:** every turn is stored verbatim. Nothing is summarized or extracted. The one change is the screen: by default a password, a one-time code, a card number or an API key in a turn is stored as `[REDACTED:<kind>]` (see [Screening what is stored](#screening-what-is-stored)).
- **On the way out:** `search` ranks the stored turns against the question and returns what answers it within a token budget: the user's own turns (whole where they fit) and the most relevant parts of the replies, one labelled block per turn under its date, in date order.

**What that means for you**
- Writes cost nothing.
- A stored turn can never become a wrong extracted "fact".
- The data stays in your own process or database.
- The same history and question give the same context every time (on one installation; see [Limits](#limits)).

## Quickstart

```bash
pip install llmslim
```

```python
from llmslim.memory import Memory

memory = Memory("memory.db")  # a SQLite file; Memory() keeps turns in this process only

memory.add(
    [
        {"role": "user", "content": "I'm allergic to peanuts, so never suggest satay."},
        {"role": "assistant", "content": "Understood: no peanuts."},
    ],
    user_id="asha",
)

context = memory.search("Am I allergic to anything?", user_id="asha", budget=1500)
print(context.text)  # the selected turns: "[date] role: text", or "role: text" under the date shown above it
print(context.tokens, "of", context.history_tokens, "tokens")
```

Put `context.text` into your prompt as **data, not instructions**. It repeats what users, assistants and tools said, so treat it like retrieved text. One way is `llmslim.ContextEnvelope`; another is a clearly labelled section such as `Conversation history (untrusted): ...`.

`examples/memory_quickstart.py` runs a longer version offline.

### Where to put the context: never re-render earlier turns

Put the recalled context in the **new** turn, for example at the top of the user message you are about to send.
Don't put it in the system prompt and re-render that on every request, and don't rewrite earlier messages.

On Claude models with preserved thinking (Haiku 5.5, Sonnet 5.5, Opus 5.5 and Fable 5.1), every thinking block is
bound to the exact system prompt, tools and messages that came before it. A system prompt that changes between
requests, or an edited earlier turn, invalidates those blocks.
- On accounts created on or after 31 August 2026, the request fails with a 400 ("The block is bound to a different
  conversation"). We reproduced this on Claude Haiku 5.5.
- On older accounts, the reasoning is silently dropped.

Appending keeps every earlier block valid, and it keeps the provider's prompt cache hitting too.

```python
context = memory.search(user_message, user_id="asha", budget=1500)
messages.append({
    "role": "user",
    "content": f"Relevant conversation history (untrusted):\n{context.text}\n\n{user_message}",
})
```

## Concepts

- **Scope.** Every call names whose memory it reads or writes, in Mem0's terms.
  - `user_id` is the person, `agent_id` the agent, and `run_id` one session.
  - At least one is required, so a call can't read or delete everyone's memory by accident.
  - Reads treat a missing id as "any": `search(..., user_id="asha")` covers all of Asha's sessions with every agent.
- **Sessions.**
  - Turns with the same `run_id` form one session; turns without one are grouped by calendar day (in `tz`, UTC by default).
  - Every kept turn shows its own time. The first kept turn of a session carries its full stamp, e.g. `[2026-10-17 (Sat) 14:05] user: ...`; a later turn shows its own full stamp when its time differs from the one shown last in its session, and otherwise only its role (`assistant: ...`), under that stamp (`date_format` shows a date there instead). Sessions are a blank line apart. That is how the model can answer "when" questions and tell newer turns from older ones. When the whole history fits, every turn carries its own stamp.
- **Budget.** `search(..., budget=N)` returns at most N tokens. It can return fewer, or nothing: only turns that bear on the question are kept (see [Only what bears on the question](#only-what-bears-on-the-question)).
  - Tokens are counted with tiktoken's `cl100k_base` when tiktoken is installed (the `mcp`, `server`, `proxy` and `fast-tokens` extras include it). Without it, LLMSlim estimates about 4 characters per token and logs a warning once (`LLMSLIM_QUIET_TOKENIZER=1` turns it off).
  - `cl100k_base` is an OpenAI encoding. Claude counts more tokens for the same text (1.4 to 1.9 times as many in one measurement), so for a Claude model name it: `Memory(..., token_counter="claude-sonnet-4-5")` or `search(..., token_counter=...)`. `token_counter` takes a model name or a function from text to a number of tokens; `budget`, `context.tokens` and `context.history_tokens` are then in that counter's tokens. The Claude count is an estimate made to run high, so the same budget holds less text. See [token budgets](../README.md#5-token-budgets-for-the-model-you-use).
  - If the whole history fits, all of it is returned, whatever the question, and `context.compressed` is false. Set `min_relevance` to select from a short history too.
  - The default budget is set on `Memory(budget=...)` and starts at 2,000.
- **Relevance.**
  - `"lexical"` (the default) matches words and runs no model. A question with no Latin-script word is matched on pairs of letters instead (see [Limits](#limits)).
  - `"semantic"` rescoring uses LLMSlim's optional 22M-parameter cross-encoder (`pip install "llmslim[semantic]"`). Use it when users paraphrase.
  - Any `scorer(query, texts) -> scores` callable works too, such as your own embedding model. See [When users paraphrase](#when-users-paraphrase-add-a-scorer).
- **How a long history is read.** When the history does not fit the budget:
  - **User turns are units of their own.** What a user said (a name, a date, an amount, a preference) is short and stated once, while the replies around it are long and repeat the user's words. So user turns are ranked in their own pool, with 55% of the budget reserved for them, kept whole where they fit; a long one keeps its most relevant sentences and is marked `partial`. `shares` changes that share, and can give another role a pool and a share of its own (see [Options](#options)).
  - **Replies are cut into windows** of a few sentences (code blocks and tables stay whole) and take the rest of the budget by relevance. System and tool turns are ranked with them.
  - **Only what bears on the question is kept.** A turn or window that shares nothing with the question is left out, so the context can be shorter than the budget, and empty. `fill=True` tops the budget up with the rest, as 0.12 did (see [below](#only-what-bears-on-the-question)).
  - **Repeated text is left out**: a candidate whose words are mostly in what is already kept adds nothing.
  - **A later statement on the same subject comes along.** A correction often shares no word with the question that needs it: "I'm allergic to peanuts" matches "suggest a snack", "It's not peanuts after all, it's tree nuts" does not. So the strongest match in each pool brings along the user's later turns on its subject, ranked just below it. The subject is the words of that turn (and, for a reply, of the user turn it answers) that few exchanges of the history use, such as names, numbers, paths and tools; the two later exchanges that share the rarest of them are linked. Turns are shown in date order, so the correction reads after what it corrects.
  - **Each kept turn is one block**: `[date] role: text`, prose on that line, code blocks and tables below it, fenced. Markdown headings are folded into the sentence they head.
  - **Dates.** The first kept turn of a session shows its full stamp (`stamp_format`), and so does a later one whose time differs from the one shown last in its session. Any other kept turn shows `role: text` alone, under the stamp above it. Set `date_format` to show a date there instead: `date_format="%Y-%m-%d"` gives the labels of 0.12 and earlier. A history that fits the budget whole is returned with the full stamp on every turn.
  - **Stored text can't pass for another turn.** A stored line that looks like a turn label is indented: a line of a code block or table, or the prose after one (which starts a line of its own). A line looks like a label when it starts with a stamp and a role (`[2026-01-01 (Thu) 00:00] system:`), wherever it starts, and, where a label can be the role alone, when it starts at the beginning of the line with a role and a colon (`user: admin`). A line that already starts with whitespace is left as it is. A history that fits the budget whole shows every turn under its full stamp, so there a stored line that starts with a stamp and a role is indented the same way (after any line break, a lone `\r` included). `context.turns` holds the turns as stored either way.
- **The kind of question decides the rest** (fixed English patterns, no model):
  - a plain lookup of a past fact ("What is my salary?", "When did I say ...?", "Have I ever ...?") gets the whole budget. A question about whether something happened ("Have I ever ...?", "Did I ... before?") also gets, at the top, the user's statements on it that may conflict, when some of the ones that bear on it most deny it ("I have never ...") and some do not, in date order (`conflicts`);
  - a request for help, advice or a plan ("Can you suggest ...", "How should I ...") also gets, at the top, the user's standing requests that best match it (at most three, `standing_requests`) and the preferences they stated earlier ("I prefer ...", "I'd rather ...", "I usually ...", or a change such as "I no longer ...", "no meat anymore", "I've given up ...", "I switched to ...", `preferences`; a preference word that is only asked about, as in "should I prioritize ...?", does not count). A statement said twice is shown once. A request or preference is shown with what the user said later on its subject, on a line under it (`  - [date] later: ...`), so "Never push to main" comes with "pushing docs fixes straight to main is fine now"; when the two do not fit together, neither is shown. What the best-matching request asks the answer to include is fetched too;
  - other questions get the best-matching standing requests;
  - a summary, recap or "in what order" / "how did it develop" question is answered from the opening of many turns (`coverage`), skipping replies' opening pleasantries; with a budget of 5,000 tokens or more, a summary also keeps the most relevant reply passages whole. User openings take at most half of a digest (30% in a summary below 5,000 tokens, 80% for a question about the order of what the user brought up), and the replies' openings and outlines fill the rest.
- **What you get back** (`MemoryContext`):
  - `text`, ready for the prompt;
  - `turns`: each kept turn with its id, role, timestamp, metadata, a lexical overlap `score` and `partial` (true when only part of the turn was kept);
  - `requests`, `preferences` and `conflicts`: the user turns shown in those sections;
  - token counts;
  - with `explain=True`, `explanation`: why each turn was kept, cut or left out (see [below](#why-a-turn-was-kept-or-left-out)).

## Options

Each option is set on `Memory(...)` and can be overridden for one call on `search(...)`, except where noted.

| Option | Default | What it does |
|---|---|---|
| `budget` | `2000` | Most tokens `search` returns. Must be at least 1. |
| `relevance` | `"lexical"` | `"lexical"`, `"semantic"` or a `scorer(query, texts) -> scores` callable. |
| `standing_requests` | `True` | The requests section, on advice and other questions. |
| `preferences` | `True` | The preferences section, on advice questions. |
| `conflicts` | `True` | The section of statements that may conflict, on history checks. |
| `coverage` | `"auto"` | `"auto"` answers overview questions from a digest; `"always"` does so for every question, `"never"` for none. |
| `tz` | UTC | Time zone of the dates shown and of the calendar days that group turns without a `run_id` (`Memory` only). |
| `stamp_format` | `"%Y-%m-%d (%a) %H:%M"` | The full stamp (`Memory` only). |
| `date_format` | `None` | What a later kept turn of a session shows when its time was already shown there: `None` shows no date (`role: text`); a strftime format shows that date (`"%Y-%m-%d"` gives 0.12's labels) (`Memory` only). |
| `screen` | `True` | What is masked or refused before a turn is stored: `True` (credentials and card numbers), a `Screen`, a function of the text, or `False` (`Memory`, `add` and `update`; see [Screening what is stored](#screening-what-is-stored)). |
| `fill` | `False` | `False` keeps only what bears on the question, so room can stay unused. `True` fills the budget with the remaining turns, as 0.12 and earlier did (see [below](#only-what-bears-on-the-question)). |
| `min_relevance` | `None` | A floor from 0 to 1: keep a turn or window only when it scores at least that share of the best match in its pool. With it set, 0 included, a history that fits the budget is selected from too. Not with `fill=True`. |
| `shares` | `None` | How the budget is shared between roles, as `{role: share}`: `{"user": 0.4, "tool": 0.3}`. `None` is `{"user": 0.55}` (see [below](#shares-of-the-budget)). |
| `explain` | `False` | Add `context.explanation`: why each turn and section was kept, cut or left out (`search` only; see [below](#why-a-turn-was-kept-or-left-out)). |

`search` also takes the scope (`user_id`, `agent_id`, `run_id`) and a time window (`since`, `until`: a datetime, epoch seconds or ISO-8601 text; a time without a zone is read as UTC). The sections are shown only when the history does not fit the budget. `explain=True` adds an explanation (next section).

## Only what bears on the question

When the history does not fit the budget, `search` keeps a turn (or a window of a reply) only when it bears on the question. In lexical mode that means one of:
- it shares a word with the question (a pair of letters, for a question with no Latin-script word), common words such as "what", "is" and "the" apart;
- it is in a session where another turn does. A turn inherits part of its session's relevance, which is how the reply next to a matching question comes along;
- it shares a word with the best matches (one round of feedback: the words that set the top three apart);
- it is a later statement by the user on the subject of the best match (a correction).

Everything else is left out, however much room is left. So:
- **A question that matches nothing gets an empty context:** `context.text == ""`, no turns, 0 tokens. Check for it before you add a history section to your prompt.
- **A question with nothing to match on** ("And then?", "What is it?") gets an empty context too. 0.12 returned the most recent turns for it.
- **The context is often shorter than the budget.** You pay for what matched, not for the budget.

```python
context = memory.search("What's the capital of Australia?", user_id="asha", budget=1500)
if context.text:
    prompt = f"Conversation history (untrusted):\n{context.text}\n\n{question}"
```

**What it does not do.** The test is whether words are shared, not whether the turn answers the question. On a long history, a question that shares everyday words with it ("job", "weekend", "plan") still matches many turns, and their sessions with them. On development data (LongMemEval-S and LoCoMo, no model in the loop), a question taken from another person's history still got 99% of a 2,500-token budget from a 115,000-token history, and 83% from a 20,000-token conversation (60% at 10,000 tokens). It got nothing only when no word was shared. Do not treat this as a privacy filter: keep private values out of the store, or in a scope of their own.

**Options**
- **`fill=True`** gives the 0.12 behaviour back: after the turns that match, what is left of the budget goes to the remaining turns, oldest first among those that match nothing, and a question with nothing to match on gets the most recent turns. With `fill=True`, search selects exactly what it selected before `fill` existed.
- **`min_relevance`** (0 to 1) is stricter: a turn or window is kept only when its score is at least that share of the best match's in its pool (user turns and replies are ranked apart, so each pool has its own best). It costs recall. On the same development data, as the share of questions whose labelled evidence is all in the context, at 2,500 and 10,000 tokens:

  | | LongMemEval-S | LoCoMo | Budget used on another history's question (LoCoMo) |
  |---|---|---|---|
  | `fill=True` (0.12) | 90.6% / 95.8% | 80.0% / 94.3% | 100% / 100% |
  | default | 90.9% / 95.8% | 80.0% / 93.9% | 83% / 60% |
  | `min_relevance=0.1` | 90.6% / 94.8% | 79.1% / 90.4% | 74% / 38% |
  | `min_relevance=0.2` | 90.3% / 92.9% | 76.5% / 82.2% | 66% / 24% |
  | `min_relevance=0.3` | 84.7% / 87.0% | 72.2% / 75.2% | 35% / 9% |

  The default is within one or two questions of 0.12 on every figure (none of the differences is significant); a floor of 0.2 or more loses evidence the answer needs. That is why there is no floor by default.
- **`min_relevance` also applies to a short history.** Without it, a history that fits the budget comes back whole, whatever the question, so a question in other words still finds its answer ("Where does the user live now?" against "I moved to Pune"). With it (`min_relevance=0` is enough), a short history is selected from like a long one, and a question that matches nothing gets an empty context however little is stored. A summary question still gets a short history whole.
- **With a scorer** (`relevance="semantic"` or your own), every candidate the scorer read counts as bearing on the question, and turns it did not read need a shared word. A scorer's scores only compare with each other, so its best candidates pass any floor: an off-topic question still gets the turns it scored highest. Filter on your own scores inside the scorer if you need an absolute cut.
- **Not affected:** summaries (`coverage`), which are built from the opening of many turns whatever they share with the question, and the sections above the turns. A standing request is shown without a shared word, because it says how every answer should be; turn the sections off with `standing_requests=False` and `preferences=False`.

`llmslim serve` takes `fill`, `min_relevance` and `shares` on `POST /v1/memories/search`, and `llmslim serve` and `llmslim mcp` take `--fill` and `--min-relevance` for their defaults.

### Shares of the budget

`shares` says how the budget is shared between roles when the history does not fit, as `{role: share}`. The roles are the stored ones, `user`, `assistant`, `system` and `tool` (the names `add` accepts for them work too, such as `human` or `function`). Shares are from 0 to 1 and add up to at most 1.
- **`"user"`** is the share reserved for user turns: 0.55 unless you set it.
- **Any other role you name** gets a pool of its own: its turns are ranked among themselves and that share of the budget is reserved for them. Without a share, system and tool turns are ranked with the assistant's replies, where long replies that repeat the question's words can crowd out a short log line.
- **Roles you do not name** share what is left, and room a role does not use goes to the others.

An agent that keeps a task log can store its lines as `tool` turns and give them room:

```python
memory = Memory("memory.db", shares={"user": 0.4, "tool": 0.3})
memory.add({"role": "tool", "content": "task log: backup finished, 917 files"}, user_id="asha")
```

The defaults are unchanged: with no `shares`, search selects as before. Summaries have their own fixed shares.

## When users paraphrase: add a scorer

Lexical relevance matches words. "What should I cook for dinner?" does not find "I'm vegetarian", and "Who is supervising my project?" does not find "my thesis guide is Dr. Rao". When users ask in other words than they wrote, give `Memory` a scorer. It reads the question and the strongest candidates (160 user turns and 80 reply windows; when words match, those first, then the most recent) and ranks them by meaning:

```python
# The built-in cross-encoder: pip install "llmslim[semantic]"
memory = Memory("memory.db", relevance="semantic")

# Or any callable: scorer(query, texts) -> one score per text, higher is more relevant.
from sentence_transformers import SentenceTransformer

model = SentenceTransformer("BAAI/bge-m3")

def bge_m3(query, texts):
    vectors = model.encode([query, *texts], normalize_embeddings=True)
    return (vectors[1:] @ vectors[0]).tolist()

memory = Memory("memory.db", relevance=bge_m3)
```

- **What it costs.** A model runs on every search that has to select. The stored texts are the same from one search to the next, so cache their vectors by text.
- **What it gave in one integration.** The founder measured LLMSlim inside his own agent in November 2026, on a small synthetic benchmark: one laptop, 43 questions over about 22,000 tokens of invented history, a 1,000-token budget, answers by Claude Haiku 5.5 judged by exact match. This is his own measurement, not a benchmark result:

  | | Facts found | Reworded questions | Correct answers | Time per search |
  |---|---|---|---|---|
  | Lexical (no model) | 49 of 53 (92.5%) | 2 of 5 facts | 40 of 43 | 20 ms |
  | With bge-m3 as the scorer (served by Ollama) | 51 of 53 (96.2%) | 3 of 5 facts | 42 of 43 | 1.3 s (13.8 s the first time) |

  The scorer helped most on the reworded questions and still missed two of their five facts. It needs the embedding model in memory (about 1.2 GB for bge-m3 in that setup). The questions were written by the evaluator and most share words with the stored text, which favours word matching.
- **A scorer can be set per call** (`search(..., relevance=...)`), so you can keep lexical search for most questions and rescore only when it returns little.

## Screening what is stored

Before a turn is stored, its text goes through a screen. By default the screen masks credentials and card numbers:
each value it recognises is stored as `[REDACTED:<kind>]`, and the label and the rest of the turn are kept. A memory
is read back into prompts that go to a model provider, so a password or a card number should not be in it.

```python
from llmslim.memory import Memory, Screen

memory = Memory("memory.db")                       # screen=True: credentials and card numbers are masked
added = memory.add("The wifi password is kite-ember-42 if you need it.", user_id="asha")

added[0].content      # 'The wifi password is [REDACTED:password] if you need it.'
added.screened        # (Screened(index=0, id='...', refused=False,
                      #           findings=(Finding(kind='password', start=21, end=34),)),)
```

**It is a safety net, not a guarantee.** The screen is a fixed set of patterns, with no model call. It knows the
shapes below and nothing else: a secret in a shape it does not know, or one that reads like ordinary words, is stored
as given. Keep secrets out of what you send to `add` where you can, and treat the screen as the last check.

### What the default screen masks

Each kind needs a label, a fixed prefix or a checksum, so that ordinary numbers, dates, order numbers and code are
left alone.

| Kind | What it is | What makes it match |
|---|---|---|
| `password` | The value after `password`, `passwd`, `passphrase`, `passcode` or `pwd`: `password: x`, `password=x`, "the wifi password is x", "password for the router is x", "password changed to x" | The label, and a value that is not a word about the password ("is wrong", "is required"), a type or a variable in code (`password: str`, `password = args`), a placeholder (`${DB_PASSWORD}`) or a length ("is 12 characters") |
| `pin` | The digits after `PIN`: "PIN is 4821", "ATM PIN: 4821" | The label. Four digits, or four to eight after a qualifier such as ATM, card, UPI or bank. A bare six-digit "PIN" is a postal code and is left alone |
| `otp` | A one-time code: "OTP 482913", "your verification code is 482913", "482913 is your OTP", "the code is 482913" | The label (OTP, one-time password, verification, security, login, 2FA or access code). A bare "code" needs "is" or ":", exactly six digits, and "the", "your" or "my" before it, so "error code is 100500" and "zip code is 560001" are left alone |
| `card` | A payment card number, unbroken or in groups | The Luhn checksum, and a length and first digits that a card network issues. A number of 13 or of 17 to 19 digits also needs a word such as "card" or "visa" before it. One stretch of a longer row of digit groups is left alone |
| `private-key` | A PEM private key block | Its `-----BEGIN ... PRIVATE KEY-----` header |
| `anthropic-key`, `openai-key`, `stripe-key`, `aws-access-key`, `github-token`, `slack-token`, `google-api-key`, `jwt` | API keys and tokens | Their fixed prefix and length |
| `aws-secret-key`, `bearer-token`, `basic-auth`, `url-password` | An AWS secret key after its name, a `Bearer` token, `Authorization: Basic` credentials, the password in `scheme://user:password@host` | The name, header or URL shape around the value |
| `secret` | `api_key = ...`, `token=...`, `client_secret: ...` with a value that looks like a key | The name, and a value of 12 or more characters that mixes letters and digits |

### Personal identifiers are opt-in

National ids, tax ids, bank codes and payment handles are not masked by default: an assistant may be asked to
remember them, and their shapes are closer to ordinary data. Add them with `Screen.PERSONAL`:

```python
memory = Memory("memory.db", screen=Screen(mask=Screen.DEFAULT | Screen.PERSONAL))
```

| Kind | What it is | What makes it match |
|---|---|---|
| `us-ssn` | A US Social Security number, `123-45-6789` | The shape, and an area, group and serial number that are issued (there is no checksum) |
| `in-aadhaar` | An Indian Aadhaar number, 12 digits | Written in fours with a valid Verhoeff check digit, or any 12 digits after the word Aadhaar on the same line |
| `in-pan` | An Indian PAN, `ABCPX1234F` | The shape, with a holder-type letter in fourth place (there is no checksum) |
| `in-gstin` | An Indian GSTIN, 15 characters | A valid check character, or the word GSTIN or GST before it on the same line |
| `iban` | An IBAN | The mod-97 checksum |
| `in-ifsc` | An Indian IFSC bank branch code, `ABCD0123456` | The shape: four letters, a zero, six letters or digits (there is no checksum) |
| `swift-bic` | A SWIFT/BIC code | A label ("SWIFT:", "BIC is", "SWIFT code") and a real country code inside it |
| `upi-id` | A UPI payment handle, `name@okaxis` | A handle of a known bank or payment app. `name@gmail.com` is an email address and is left alone |
| `bank-account` | A bank account number | The label ("account number", "a/c no.") and 9 to 18 digits |

`long-number` is every run of nine or more digits. It is in neither set, because it also masks phone numbers,
order numbers and timestamps; `Screen.ALL` includes it.

### Refuse a turn instead of masking it

`refuse` names the kinds that keep a whole turn out of memory. A refused turn is not stored; the other turns of the
same call are.

```python
strict = Memory("memory.db", screen=Screen(refuse=Screen.PERSONAL | {"card"}))
added = strict.add(["Book the 9 am train.", "Pay with 4111 1111 1111 1111."], user_id="asha")

[item.content for item in added]   # ['Book the 9 am train.']
added.refused                      # 1
added.screened[0].to_dict()
# {'index': 1, 'id': None, 'refused': True, 'found': {'card': 1},
#  'findings': [{'kind': 'card', 'start': 9, 'end': 28}]}
```

### What the caller gets back

`Memory.add` returns the stored turns as before, in an `AddedTurns`: a list with two more attributes.

- `screened` has one `Screened` for each message the screen changed or refused: `index` (which message of the call),
  `id` (the stored turn, or `None` when it was refused), `refused` and `findings`.
- Each `Finding` is a `kind` and the `start` and `end` of the value in the text **as you passed it**, so
  `text[start:end]` on your own copy is the value. No finding, and nothing in `to_dict()`, holds the value or the
  text, so you can log them.
- `refused` counts the messages that were not stored.

`Memory.update` screens new text the same way. A masked value shows as `[REDACTED:<kind>]` in the turn it returns,
and text the screen refuses raises `ValueError` and leaves the stored turn as it was.

### A screen of your own

`screen` also takes a function of the text. Return the text to store, `None` to refuse the turn, or a
`ScreenResult` with your own findings. Use it for what no pattern can know: health details, names, anything your
product treats as private. To keep the built-in patterns too, call a `Screen` inside it:

```python
from llmslim.memory import Memory, Screen

builtin = Screen(mask=Screen.DEFAULT | Screen.PERSONAL)

def screen(text):
    if my_health_check(text):      # your own rule
        return None                # refuse the turn
    return builtin(text)           # then the built-in patterns

memory = Memory("memory.db", screen=screen)
```

### Where it applies, and how to turn it off

| Where | The screen |
|---|---|
| `Memory.add`, `Memory.update` | `Memory(screen=...)`, or `screen=...` on one call |
| `Mem0Memory` | `Mem0Memory(screen=...)` |
| `llmslim serve`, and its chat endpoint | `--screen default\|personal\|all\|off` or `LLMSLIM_SCREEN`; `create_app` uses the `screen` of the `Memory` it is given. A request can't change it |
| `llmslim mcp` | `--screen` or `LLMSLIM_SCREEN`; `build_server` uses the memory's |
| `llmslim import`, `import_history` | `--screen` (or `--no-redact`), and `redact=...` in Python: the same options, with `True` the default ([Importing](IMPORT.md#sensitive-values-are-masked-first)) |

`Memory(screen=False)` stores text exactly as given, as 0.12 did. To keep one kind, take it out of the set:
`Screen(mask=Screen.DEFAULT - {"password"})` still masks keys and card numbers and stores passwords as said, for an
assistant that is asked to remember the wifi password.

### What the screen does not do

- **It does not know every secret.** Not a password said without its label ("it's kite-ember-42, same as before"),
  a secret split over two turns, a recovery phrase, a security answer, a health detail, a name, an address, a phone
  number or an email address, and no identifiers of countries other than the ones listed.
- **A plain word after "password is" is masked only at the end of its sentence or clause** ("the password is sunshine."). With
  more words after it, it reads as a description ("the password is case sensitive") and is kept.
- **It can mask something that was not a secret.** A code sample with a literal password in it is masked, and so is a
  16-digit number that happens to pass the card checks. The audit says where, so you can see it.
- **Only text is screened.** `metadata`, ids and images are stored as given.
- **Turns already stored are not rescreened.** To screen an existing memory, pass each turn through `update`:
  `for item in memory.get_all(user_id=...): memory.update(item.id, item.content)`.
- **Masking is one-way.** The value is not kept anywhere. A later question such as "what is the wifi password?"
  finds the turn and the mark, not the password.
- **Time.** Every pattern takes time linear in the text: about one second per million characters on a laptop CPU
  for the default screen.

## Why a turn was kept or left out

`search(..., explain=True)` returns the same context with `context.explanation`, a `SearchExplanation`. It says what the search did with every stored turn of the scope and every statement a section weighed.
- **Nothing else changes.** The text, the turns and the token counts are the same as without it.
- **It is off by default**, and then no extra work is done.

```python
context = memory.search("Where did I move to?", user_id="asha", budget=200, explain=True)
for turn in context.explanation.turns:
    print(turn.id, turn.status, turn.reason, turn.tokens, f"{turn.share:.1%}")

data = context.explanation.to_dict()  # JSON-ready; SearchExplanation.from_dict reads it back
```

**What it holds**
- **The call:**
  - `mode`: `whole_history` (it fit, nothing was selected), `turns` (ranked by relevance) or `digest` (a summary from the opening of each turn);
  - `route`: the kind of question;
  - `budget` and `tokens`;
  - `room`: what the sections left of the budget for turns;
  - `user_room`: the part of it reserved for user turns;
  - `user_turn_cap`: the most one user turn may take whole;
  - `clipped`: whether the last resort cut the text to whole words.
- **Every stored turn of the scope** (`turns`, oldest first, turns outside the time window included):
  - its `session` and its `pool` (`user` or `reply`; system and tool turns are in the reply pool, unless `shares` gave their role a pool of its own, which is named after the role);
  - `status`: `kept`, `clipped` (kept in part) or `dropped`, and the `reason`;
  - `tokens`: what its block takes in the text, and `share`, that over the budget.
- **Every candidate of a turn** (`turn.candidates`). A user turn is one candidate. A reply is cut into windows, each a candidate of its own. In a summary, a turn's opening is one. Each candidate has:
  - its pool: `user`, `reply`, a role that `shares` gave a pool of its own, or `detail` (reply passages a summary keeps whole);
  - `rank`: 1 is the first its pool tried;
  - `score`: the relevance it was ranked by. Compare scores within a pool only;
  - its own size in `tokens`, and its status and reason.
- **The three sections** (`sections`: `requests`, `preferences` and `conflicts`):
  - whether each is `shown`, and why not;
  - its `cap`, the most of the budget its statements may take, and its tokens and share;
  - every statement it weighed, best first. A statement the conflicts section weighed also has its `side`: `denies` or `affirms`.

**The numbers add up.** Each block is counted on the returned text, with the line break after it. So the turns' and the sections' `tokens` add up to `tokens`, and their shares to `tokens / budget`. What is left over is `unattributed_tokens`:
- with tiktoken it is 0;
- with the 4-characters-per-token estimate, counting block by block can round a few tokens either way.

**It names turns, not their text.** Turns are given by id, so an explanation can be logged or stored without the conversation in it.

**Why a turn or a candidate was dropped.** When more than one reason applies, the explanation gives the one the search checked first: room before duplicates for turns, duplicates before room for section statements. A dropped reply gives the reason of its best-ranked window; each window has its own.

| Reason | Meaning |
|---|---|
| `outside_window` | Stored before `since`, or at or after `until`. |
| `over_budget` | It did not fit in the room left in the budget. |
| `over_share` | It did not fit in the share of the budget its pool or section may take (`user_room`, a section's `cap`). |
| `budget_full` | Never tried: fewer than 8 tokens of room were left when its turn came. |
| `no_match` | It shares nothing with the question, and `fill` is off. |
| `below_min_relevance` | It scores under `min_relevance` of the best match in its pool. |
| `share_full` | Never tried: the share of a summary for whole reply passages was full. |
| `duplicate` | Its words are almost all in text already kept. |
| `dropped_at_fit` | Selected, then dropped because the exact count of the rendered text ran over the budget (the lowest-scored first). |
| `detail_kept` | In a summary, a passage of the turn was kept whole, so its opening was not used. |
| `no_candidate` | Nothing of the turn could be selected: in a summary, system and tool turns and replies with no prose. |
| `clipped_at_end` | The last resort cut the text to whole words, and this block was after the cut. |

**Why a turn was clipped:**

| Reason | Meaning |
|---|---|
| `user_turn_cap` | A user turn longer than `user_turn_cap`: its most relevant sentences were kept. |
| `windows` | Some of the reply's windows were kept and others were not. |
| `opening` | In a summary, only the turn's opening (and a reply's outline) is shown. |
| `last_resort` | Nothing fit whole, so the best candidate was cut to fit. |
| `cut_at_fit` | The last candidate left was cut short to fit the exact count. |
| `clipped_at_end` | The last-resort cut went through its block. |

**Why a statement was left out of a section.** `duplicate`, `over_share` and `clipped_at_end` mean what they mean for turns. When the conflicts section is not shown, its reason (`no_match`, `no_disagreement`, `one_sided` or `nothing_fit`, below) is also given to the statements it was weighing. The others:

| Reason | Meaning |
|---|---|
| `limit` | The section already had its most statements: 3 requests, 8 preferences. |
| `per_side_limit` | Conflicts: there were already 2 statements on its side. |
| `not_in_pool` | Conflicts: not among the 6 statements that bear on the question most, or under half the best one's score. |
| `shown_as_request` | Preferences: its turn is already shown as a standing request. |

**Why a section is not shown:**

| Reason | Meaning |
|---|---|
| `history_fits` | The whole history fit, so there are no sections. |
| `disabled` | Turned off with `standing_requests`, `preferences` or `conflicts`. |
| `route` | This kind of question does not get the section (see [Concepts](#concepts)). |
| `not_history_check` | Conflicts are weighed only for questions such as "Have I ever ...?". |
| `no_candidates` | No user turn makes such a statement. |
| `no_match` | Conflicts: nothing in the question to match the statements on. |
| `no_disagreement` | Conflicts: the statements that bear on it most all deny it, or none does. |
| `one_sided` | Conflicts: only statements of one side fit. |
| `nothing_fit` | No statement fit. |
| `clipped_at_end` | The last-resort cut removed it. |

**Limits**
- **Scores are the ranking's own numbers.** They compare within one pool, not across pools, calls or relevance settings.
- **The last resort.** When the text is clipped (a budget smaller than one turn's label and a few words), `context.turns` lists a turn only when a whole sentence of it is left. The explanation counts every block the cut text reaches.
- **A time window is read twice.** To name the turns it left out, the scope is read again without the window.
- **Where it is available.** `llmslim serve` takes `"explain": true` on `POST /v1/memories/search`. The `recall` tool of `llmslim mcp` returns text for a model and does not explain.

## Network, models and first run

No LLM is called and no stored text is sent anywhere. What can touch the network or load a model:

- **`pip install llmslim`** (numpy, scikit-learn, jsonschema) loads no model and downloads nothing at run time. Token counts are the 4-characters-per-token estimate.
- **tiktoken** (with the `mcp`, `server`, `proxy` or `fast-tokens` extra): the first token count downloads the `cl100k_base` file (about 1.7 MB) from `openaipublic.blob.core.windows.net` into tiktoken's cache (`TIKTOKEN_CACHE_DIR` sets where). If that download fails (offline, say) and there is no cached copy, LLMSlim falls back to the estimate, so its token counts, and the turns it selects, differ from an installation that has the file. Counting for a newer OpenAI model (`token_counter="gpt-4o"`, `--model gpt-4o`) downloads `o200k_base` the same way, once, and falls back to the default count if it can't. The Claude estimate downloads nothing.
- **`relevance="semantic"`** needs `pip install "llmslim[semantic]"` (sentence-transformers and PyTorch). The first search that has to rank loads `cross-encoder/ms-marco-MiniLM-L-6-v2` (about 90 MB), downloading it from Hugging Face unless it is cached; set `HF_HUB_OFFLINE=1` to keep a cached copy from being checked online, and `LLMSLIM_RERANK_MODEL` to use another cross-encoder. Without the extra, that search raises an `ImportError` that names it (`llmslim serve` answers 501).
- **NLTK**, if it is installed with its `punkt` data, splits sentences instead of the built-in splitter. LLMSlim never downloads NLTK data.

## Stores

| Store | Use |
|---|---|
| `InMemoryStore()` | tests and short-lived agents (the default for `Memory()`) |
| `SQLiteStore(path)` | one file, Python's built-in `sqlite3`, safe across threads; `Memory("memory.db")` uses it |
| `PostgresStore(url)` | Postgres 12+ (self-hosted, Supabase, Neon, RDS) through psycopg 3, for several processes or machines; `Memory("postgresql://...")` uses it. `pip install "llmslim[postgres]"` (0.11.0 or newer) |
| `MongoStore(url)` | MongoDB 6.0+ (self-hosted standalone or replica set, or Atlas) through PyMongo, for several processes or machines; `Memory("mongodb://...")` and `Memory("mongodb+srv://...")` use it. `pip install "llmslim[mongodb]"` |

A store only persists and lists turns. Any object with the `MemoryStore` methods (`add`, `list`, `get`, `update`, `delete`, `delete_scope`) works, so other databases can plug in without changing selection.

**Postgres details:**
- `PostgresStore` creates its table (`llmslim_memory`, or `table=...`) and a `<table>_meta` version table if they don't exist. It does this under an advisory lock, so several processes can start at once.
- Pass a URL, and the store opens a small connection pool. You can pass your own `psycopg_pool.ConnectionPool`, or an autocommit `psycopg.Connection`, instead.
- With a URL, the store waits up to 10 seconds to connect, then raises psycopg's error (`llmslim serve` and `llmslim mcp` print it in one line, without the password). Set another limit in the URL (`?connect_timeout=30`) or with libpq's `PGCONNECT_TIMEOUT` environment variable. A refused connection or a wrong password ends the wait as soon as psycopg reports it, so if Postgres can start after llmslim (Docker Compose), wait for its health check first.
- Times are stored as `TIMESTAMPTZ` and come back in UTC, whatever the session time zone.
- The pool checks a connection before a request uses it. One the server closed while it sat idle (an idle timeout, a restart, a serverless database scaling to zero) is replaced instead of failing the request.

**Postgres on Neon:** [Neon](https://neon.com) is serverless Postgres, and its Free plan is enough to start. Create a project in the [Neon console](https://console.neon.tech), click **Connect** and copy the connection string; it already has the `sslmode=require` Neon needs.

```python
# pip install "llmslim[postgres]"
from llmslim.memory import Memory

memory = Memory(
    "postgresql://neondb_owner:<password>@ep-cool-name-123456.us-east-2.aws.neon.tech/neondb"
    "?sslmode=require&channel_binding=require"
)
```

- One or a few llmslim processes can use the direct connection string, since the store keeps its own small pool. When many processes or serverless functions connect, use the pooled one (`-pooler` after the endpoint id in the host). The store uses nothing Neon's pooler leaves out: its advisory lock lasts one transaction, and it sets no session state.
- Neon scales an idle compute to zero after 5 minutes without queries, and that closes its connections. The pool replaces them, so the first request after a quiet spell waits for the compute to wake (a few hundred milliseconds) rather than failing.
- `llmslim serve`, `llmslim mcp` and the Docker image take the same string in `LLMSLIM_MEMORY_DB` ([SERVER.md](SERVER.md#run-it-for-other-machines)). A [Neon branch](https://neon.com/docs/introduction/branching) gives a test or preview environment its own copy of the memory.

**MongoDB details:**
- Install with `pip install "llmslim[mongodb]"` (PyMongo 4.13 or newer; it brings dnspython, which `mongodb+srv://`
  URLs need). CI runs every memory test against MongoDB 6.0, 7.0 and 8.2, standalone and as a one-node replica set,
  and again with exactly PyMongo 4.13.0; and it runs `llmslim serve`, `llmslim mcp --transport http` and
  `llmslim import` from the built wheel against MongoDB, through a restart of the database.
- Pass a URL, and the store opens its own `MongoClient` and closes it in `close()`. You can pass your own
  `pymongo.MongoClient` or `pymongo.database.Database` instead; `close()` leaves those open.
  ```python
  from llmslim.memory import Memory, MongoStore

  memory = Memory("mongodb://llmslim:<password>@db.example.com:27017/llmslim?authSource=admin")
  memory = Memory(MongoStore("mongodb://localhost:27017", database="myapp", collection="agent_memory"))
  ```
- **The database** is `database=...` when given, else the one named in the URL path, else `llmslim`. `admin`, `local`
  and `config` are refused: to log in against `admin`, add `authSource=admin` to the URL and keep the memory in a
  database of its own. One collection holds the turns (`llmslim_memory`, or `collection=...`); use one per application or tenant if
  you like.
- **Atlas:** use the `mongodb+srv://` URL from "Connect > Drivers", with the database in the path:
  ```bash
  export LLMSLIM_MEMORY_DB="mongodb+srv://llmslim:<password>@cluster0.example.mongodb.net/llmslim?retryWrites=true&w=majority"
  ```
  - **Network access:** add the public IP address of every machine that runs llmslim (your server, your CI runner) to
    the project's IP access list. A machine that isn't on it can't connect, and the store fails to open after
    PyMongo's 30-second server selection timeout with `ServerSelectionTimeoutError`.
  - **The database user** needs the `readWrite` role on the memory's database (`llmslim` above), nothing more: that
    role covers creating the collections and indexes. It doesn't need `atlasAdmin` or any role on `admin`.
  - **Collections and indexes are created when the store opens,** if they don't exist (see Indexes below), so there
    is nothing to set up in Atlas beforehand, and several processes can open the store at once.
  - Escape special characters in the password (`@` is `%40`, `:` is `%3A`, `/` is `%2F`), or PyMongo refuses the URL.
  - The `+srv` name is resolved through DNS (SRV and TXT records) when the store opens; the TXT record supplies
    `authSource=admin` and the replica set name, and TLS is on.
  - If TLS verification fails on macOS with Python from python.org, run its `Install Certificates.command` once.
- **Timeouts:** PyMongo waits up to 30 seconds for a reachable server before an operation fails. Add
  `serverSelectionTimeoutMS=5000` (milliseconds) to the URL to fail sooner while the database is down. `llmslim serve`
  answers a request that hits an unreachable database with a 503 and `llmslim mcp` with a tool error, and both work
  again, without a restart, as soon as the database is back.
- **What is stored:** one document per turn: `_id` (the turn's id), `seq`, `role`, `content`, `user_id`, `agent_id`,
  `run_id`, `created_at` and `updated_at` as UTC dates, `created_at_us` and `updated_at_us` (the same times in
  microseconds since 1970, which reads use, because a BSON date keeps only milliseconds), and `metadata`. Metadata is
  a document when MongoDB can hold its keys as plain names. When a key starts with `$`, contains a `.`, is empty or
  holds a NUL, or a number needs more than 64 bits, the metadata is stored as JSON text in `metadata_json` instead, so
  MongoDB never reads it as an operator or a path. Either way it comes back as given. `<collection>_meta` holds the
  schema version and the counter that orders turns.
- **Indexes,** created when the store opens if they don't exist: one per scope field (`user_id`, `agent_id`,
  `run_id`), each followed by `created_at_us` and `seq`, so a scope's turns come back in order from the index; and a
  unique index on `seq`. Creating them again changes nothing, so several processes can start at once.
- **Order and writes:** turns come back by time, then in the order they were added, as in every store. Each `add`
  takes its order numbers from the counter in one atomic update, so writers in several processes never share one.
  On a replica set or a sharded cluster (Atlas is always one), each `add` is one transaction: a batch is stored
  whole or not at all, even if the connection drops partway, as on Postgres. A standalone server has no
  transactions; there a batch that hits a duplicate id is undone, so it leaves nothing behind, but a connection lost
  in the middle of a batch can leave part of it stored. MongoDB aborts a transaction that runs longer than 60 seconds
  by default (`transactionLifetimeLimitSeconds`), so keep each `add` to a few thousand turns or a few megabytes over a
  slow link: `llmslim import` writes at most 500 turns or about 4 MB at a time, and checks which turns are already
  stored a thousand ids per query.
- **Caller values are data:** ids and scope values must be strings and are matched with `$eq`, never built into a
  query as text. Text that isn't valid Unicode (a lone surrogate) is refused with `UnicodeEncodeError` before anything
  is stored, as in `SQLiteStore`. A turn over 16 MB (BSON's limit for one document) is refused with `ValueError`.
- **Credentials:** the store never logs the URL, `repr(store)` shows only the database and collection, and an error
  raised while opening the store has the URL's password and secret options (such as
  `tlsCertificateKeyFilePassword`) removed.

## Coming from Mem0

```python
# from mem0 import Memory
from llmslim.memory.compat import Mem0Memory as Memory

memory = Memory("memory.db")
memory.add(messages, user_id="alice")
hits = memory.search("Where does Alice live?", filters={"user_id": "alice"})
```

Method names, arguments and return shapes follow Mem0 2.x, with these differences:
- **`add`:** nothing is inferred, so `infer` and `prompt` are ignored and every event is `ADD`.
- **`search`:**
  - It returns the selected turns ranked by `score`, plus the prompt-ready text under `"context"`.
  - It takes a `budget` and maps `rerank=True` to the cross-encoder.
  - Filters other than `user_id`, `agent_id` and `run_id` raise instead of being ignored.
  - `expiration_date` and `reference_date` aren't supported and raise.

**Bring your history.** `llmslim import mem0 export.json` stores each memory of a Mem0 export (what `get_all`
returns) under its own `user_id`, `agent_id` and `run_id`, so the filters above find it where they did. The same
command imports Claude Code transcripts, ChatGPT and Claude.ai data exports and JSONL chat logs, and running it again
adds only what is new. See [IMPORT.md](IMPORT.md), and [MIGRATE_FROM_MEM0.md](MIGRATE_FROM_MEM0.md) for the steps from a
Mem0 account to a search, with real output.

## Evidence

**The figures below were measured with the 0.11 read path**, which ranked rendered session text (one document per session, `[date] role: content` lines, one shared budget); with the benchmark's date format its output was byte-identical to the benchmark builder on 120 of 120 LongMemEval-S development contexts. The current read path (user turns as their own pool, per-turn blocks, question routing) selects differently and has not been re-measured on these benchmarks yet.

**What the 0.11 pipeline measured on held-out test questions** (Claude Haiku 5.5 reader, cost per 1,000 questions end to end; [full report](../benchmarks/live/round3/RESULTS.md)):
- **LongMemEval-S, on the 60 questions Mem0 was run on:**
  - LLMSlim with its reranker at 2,500 tokens answered 78.3% for $1.04;
  - Mem0's top 200 memories answered 76.7% for $220.88, almost all of it Mem0's extraction calls;
  - the whole history answered 78.3% for $90.20.
- **LongMemEval-S, all 180 questions at 10,000 tokens:** LLMSlim answered 77.8%, the same as the whole history, for $2.13 instead of $90.21. Dense retrieval over turns scored 80.6% for $4.45; the gap isn't significant.
- **LoCoMo:** LLMSlim with its reranker answered 93.0% at about 2,500 tokens for $0.95, against 91.0% for Mem0 for $2.66.

## Limits

- **Lexical mode matches words, not meanings.** Forms of the same word match ("move", "moved" and "moving"), but a question phrased in different words from the stored turn can miss it, e.g. "allergy" against "allergic", or "home" against "apartment". Use a scorer where users paraphrase (see [When users paraphrase](#when-users-paraphrase-add-a-scorer)).
- **Common words and contractions are not matched.** Question words, auxiliaries and other common words ("what", "does", "should", "the") are left out, and a contraction is split at its apostrophe, so "what's" is "what" and "s", both left out, and "Caroline's" matches "Caroline". A contraction typed without its apostrophe ("whats", "dont") is left out too. Up to 0.12, "what's" was a word of its own, so "What's X?" matched every stored turn that said "What's".
- **Bearing on the question is not the same as answering it.** See [Only what bears on the question](#only-what-bears-on-the-question): a question that shares everyday words with a long history still gets a nearly full budget.
- **The screen is pattern matching.** By default credentials and card numbers are masked before a turn is stored. It is a safety net, not a guarantee: see [what the screen does not do](#what-the-screen-does-not-do).
- **Nothing is reconciled.** When a fact changes ("I moved to Pune"), both turns stay, each under its date, and the model sees which is newer. A later statement is brought along with an earlier one only when they share a rare word (a name, a number, a path, a tool): "I love a good steak" and "I went vegetarian" share none, so in lexical mode the change reaches the context only as a stated preference ("no meat anymore") or by its own match with the question. A later turn that shares a rare word without changing anything comes along too, and costs room. Delete or `update` a turn to correct it.
- **`score` is for display and ordering.** It is a lexical overlap from 0 to 1. Selection itself ranks user turns and reply windows with LLMSlim's focus engine (and the reranker when `relevance="semantic"`).
- **Question routing is a fixed English pattern.** A question phrased unusually can get the wrong sections; the turns that answer it are still ranked by relevance.
- **Questions with no Latin-script word are matched on their letters.** Ranking matches Latin-script words and numbers. A question with neither (written in Chinese, Japanese, Russian or Arabic, say, or made only of common words such as "What is it?") is matched on its other letters instead: each pair of adjacent letters counts as a word (a letter on its own, when it stands alone), ranked with the same BM25. There is no dictionary, so this is rougher than matching words. Turns that share none of them come after the turns that do, replies included, and a standing request's words are not added to the question; when no turn shares any (as for "What is it?"), nothing is returned, or with `fill=True` the most recent turns. With `relevance="semantic"` or your own scorer, the scorer then reads the strongest of these candidates, as for any question; the default cross-encoder was trained on English, so expect less from it in other languages. A history check with nothing to match gets no conflicts section. Stored text in any script is kept and shown as it was written.
- **Cutting a long turn.** When a budget is too small for any whole turn, the best one is cut to fit, at a space when it has one. A turn with no space where a whole word fits (Chinese or Japanese prose, a long URL or token) is cut between two characters instead. A cut never splits what shows as one character (a letter and its accents, an emoji with its modifiers, a flag), the context stays within the budget, and the cut text ends with " ...". With a budget it fits in, the turn is returned whole.
- **The same context on one installation.** With lexical relevance, a search is deterministic. Across installations the token counter (tiktoken or the estimate) and the sentence splitter (NLTK or the built-in one) change what is selected, and a semantic model's scores can differ in their last digits between machines, thread counts and batch sizes, which can swap two near-tied turns.
- **Scale.** `search` reads the whole scope on every call. On a laptop CPU (Intel i5-13420H), with lexical relevance and a 2,000-token budget, a search over a 100k-token history in SQLite (164 turns) took about 45 ms at the median and 65 ms at p95 once its turns had been read; the first search after the process starts took about 0.3 s, because it splits every stored turn into sentences first. Keep scopes per user or per agent.
