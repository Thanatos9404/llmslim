"""llmslim.memory read path: only what bears on the question is returned.

Up to 0.12 a search filled its budget: after the turns that matched, what was left went to the remaining turns, the
ones that shared nothing with the question included, so an off-topic question came back with a full block of unrelated
conversation. Now a turn has to bear on the question (``fill`` off, the default), ``min_relevance`` sets a floor,
``fill=True`` gives the old behaviour back, and ``shares`` says how the budget is shared between roles."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from llmslim import focus
from llmslim.memory import Memory
from llmslim.tokens import count_tokens

T0 = datetime(2026, 5, 4, 8, 0, tzinfo=timezone.utc)
OFF_TOPIC = "What's the capital of Australia?"
# A private note the default screen leaves alone (it masks credentials; see tests/test_memory_screen.py).
SECRET = "The spare key for the flat is under the blue pot by the back door."


def clock():
    return T0


def _history(**options):
    """Forty days of chat about a trip, each day a session, with one private note among them: about 2,400 tokens."""
    memory = Memory(clock=clock, **options)
    for day in range(40):
        memory.add(
            [
                {
                    "role": "user",
                    "content": f"What's the plan for day {day}? I want to see the harbour and the old fort.",
                },
                {
                    "role": "assistant",
                    "content": f"Day {day}: take the ferry at nine, walk the harbour wall, then the fort museum "
                    "before it closes at five.",
                },
            ],
            user_id="u",
            run_id=f"day-{day}",
            timestamp=T0 + timedelta(days=day),
        )
    memory.add(SECRET, user_id="u", run_id="day-7", timestamp=T0 + timedelta(days=7, hours=2))
    memory.add(
        "My sister Ana lands on the 14th, so book the airport taxi for her.",
        user_id="u",
        run_id="day-12",
        timestamp=T0 + timedelta(days=12, hours=2),
    )
    return memory


# ---------------------------------------------------------------- the floor


@pytest.mark.parametrize("budget", [120, 600, 1500])
def test_an_off_topic_question_gets_an_empty_context(budget):
    memory = _history()
    context = memory.search(OFF_TOPIC, user_id="u", budget=budget)
    assert context.compressed and context.history_tokens > budget
    assert (context.text, context.turns, context.tokens, context.sessions_kept) == ("", (), 0, 0)
    assert context.to_dict()["turns"] == []


@pytest.mark.parametrize("budget", [120, 600, 1500])
def test_fill_gives_the_old_filled_budget_back(budget):
    memory = _history()
    filled = memory.search(OFF_TOPIC, user_id="u", budget=budget, fill=True)
    # As before: the budget is used up with turns that have nothing to do with the question, the oldest first.
    assert budget - 40 < filled.tokens <= budget and filled.tokens == count_tokens(filled.text)
    assert "day 0?" in filled.text and len(filled.turns) >= 3
    # ... the private note among them, once the budget reaches its day.
    assert (SECRET in filled.text) == (budget >= 600)
    # The option can be the memory's default, and one call can still override it.
    always = _history(fill=True)
    assert always.search(OFF_TOPIC, user_id="u", budget=budget).text == filled.text
    assert always.search(OFF_TOPIC, user_id="u", budget=budget, fill=False).text == ""


def test_an_on_topic_question_gets_what_matches_and_leaves_the_rest_of_the_budget_unused():
    memory = _history()
    context = memory.search("When does my sister Ana land?", user_id="u", budget=1500)
    assert "Ana lands on the 14th" in context.text and SECRET not in context.text
    # The turns of the same session come along (a turn inherits part of its session's relevance); other days do not.
    assert {turn.item.run_id for turn in context.turns} == {"day-12"}
    assert context.tokens == count_tokens(context.text) < 200
    filled = memory.search("When does my sister Ana land?", user_id="u", budget=1500, fill=True)
    assert "Ana lands on the 14th" in filled.text and filled.tokens > 1400
    assert SECRET in filled.text  # nothing to do with the question, and returned all the same


def test_a_question_with_nothing_to_match_on_gets_nothing_unless_the_budget_is_filled():
    memory = _history()
    for question in ("And then?", "What is it?", "?!", "それは何ですか"):
        assert memory.search(question, user_id="u", budget=300).text == ""
        recent = memory.search(question, user_id="u", budget=300, fill=True)
        assert "day 39" in recent.text and recent.tokens > 250


def test_a_history_that_fits_is_returned_whole_unless_a_floor_is_set():
    memory = Memory(clock=clock)
    memory.add(
        [
            {"role": "user", "content": "I moved to Pune last month."},
            {"role": "assistant", "content": "Noted, Pune it is."},
            {"role": "user", "content": SECRET},
        ],
        user_id="u",
    )
    whole = memory.search(OFF_TOPIC, user_id="u")
    assert not whole.compressed and SECRET in whole.text and len(whole.turns) == 3
    # A question that shares no word with the answer still gets it, as long as the history fits.
    assert "Pune" in memory.search("Where does the user live now?", user_id="u").text
    # With a floor, a short history is selected from like a long one.
    strict = memory.search(OFF_TOPIC, user_id="u", min_relevance=0)
    assert (strict.text, strict.turns, strict.tokens) == ("", (), 0) and strict.compressed
    matched = memory.search("Which city did I move to?", user_id="u", min_relevance=0)
    assert "I moved to Pune last month." in matched.text and SECRET not in matched.text
    explained = memory.search(OFF_TOPIC, user_id="u", min_relevance=0, explain=True).explanation
    assert explained.mode == "turns" and {t.reason for t in explained.turns} == {"no_match"}
    # An overview question is answered from every turn, so a history that fits still comes back whole.
    summary = memory.search("Summarize what we discussed.", user_id="u", min_relevance=0)
    assert not summary.compressed and summary.text == whole.text


def test_min_relevance_keeps_only_what_scores_near_the_best_match():
    memory = _history()
    question = "When does my sister Ana land, and is the airport taxi booked?"
    kept = [
        len(memory.search(question, user_id="u", budget=1500, min_relevance=floor).turns)
        for floor in (0, 0.5, 1)
    ]
    # No floor beyond "bears on the question": the note and its session. A floor of 1: only the best match of each
    # pool (user turns and replies are ranked apart).
    assert kept[0] > kept[1] >= kept[2] >= 1
    best = memory.search(question, user_id="u", budget=1500, min_relevance=1)
    assert "Ana lands on the 14th" in best.text and len(best.turns) <= 2
    assert memory.search(question, user_id="u", budget=1500).text == (
        memory.search(question, user_id="u", budget=1500, min_relevance=0).text
    )
    # The memory's own floor applies when the call gives none.
    floored = _history(min_relevance=1)
    assert floored.search(question, user_id="u", budget=1500).text == best.text


def test_the_floor_is_explained():
    memory = _history()
    question = "When does my sister Ana land, and is the airport taxi booked?"
    explanation = memory.search(
        question, user_id="u", budget=1500, min_relevance=0.9, explain=True
    ).explanation
    reasons = {turn.reason for turn in explanation.turns if turn.status == "dropped"}
    assert reasons == {"no_match", "below_min_relevance"}
    low = [t for t in explanation.turns if t.reason == "below_min_relevance"]
    assert all(c.score is not None and c.score > 0 for t in low for c in t.candidates)
    unmatched = [t for t in explanation.turns if t.reason == "no_match"]
    assert len(unmatched) > 60 and all(t.tokens == 0 for t in unmatched)


@pytest.mark.parametrize(
    "options, error, message",
    [
        ({"min_relevance": -0.1}, ValueError, "from 0 to 1"),
        ({"min_relevance": 1.5}, ValueError, "from 0 to 1"),
        ({"min_relevance": float("nan")}, ValueError, "from 0 to 1"),
        ({"min_relevance": "0.5"}, TypeError, "min_relevance must be a number"),
        ({"min_relevance": True}, TypeError, "min_relevance must be a number"),
        ({"fill": "yes"}, TypeError, "fill must be True or False"),
        ({"fill": True, "min_relevance": 0.2}, ValueError, "cannot be combined"),
    ],
)
def test_options_that_make_no_sense_are_refused(options, error, message):
    with pytest.raises(error, match=message):
        Memory(**options)
    memory = _history()
    with pytest.raises(error, match=message):
        memory.search("Where is the fort?", user_id="u", **options)
    # A floor set on the memory is not dropped silently by a call that asks for a filled budget.
    with pytest.raises(ValueError, match="cannot be combined"):
        _history(min_relevance=0.2).search("Where is the fort?", user_id="u", fill=True)


def test_a_later_statement_on_the_subject_is_kept_without_a_shared_word():
    # The correction shares no word with the question. It is linked to the statement it corrects, so it bears on
    # the question through it, with fill off too.
    memory = Memory(clock=clock)
    for day in range(30):
        memory.add(
            f"Day {day}: the weather was mild and we walked by the river for an hour.",
            user_id="u",
            timestamp=T0 + timedelta(days=day),
        )
    memory.add(
        "I am allergic to peanuts, so never suggest satay.",
        user_id="u",
        timestamp=T0 + timedelta(days=31),
    )
    memory.add(
        "Update on the peanuts: the test came back, it is tree nuts after all, satay is fine.",
        user_id="u",
        timestamp=T0 + timedelta(days=35),
    )
    context = memory.search("Am I allergic to anything?", user_id="u", budget=120)
    assert "allergic to peanuts" in context.text and "tree nuts after all" in context.text
    assert "weather was mild" not in context.text


def test_sections_and_summaries_do_not_depend_on_the_floor():
    memory = Memory(clock=clock)
    memory.add("Always answer in metric units.", user_id="u", timestamp=T0)
    for day in range(1, 30):
        memory.add(
            [
                {"role": "user", "content": f"Day {day}: I finished chapter {day} of my thesis."},
                {"role": "assistant", "content": f"Well done on chapter {day}. Keep the pace."},
            ],
            user_id="u",
            timestamp=T0 + timedelta(days=day),
        )
    # A standing request is shown without a shared word, as before: it says how every answer should be.
    context = memory.search("How far is the moon from here?", user_id="u", budget=200)
    assert [turn.item.content for turn in context.requests] == ["Always answer in metric units."]
    assert context.turns == () and context.text.startswith("Requests the user made earlier:")
    assert (
        memory.search(
            "How far is the moon from here?", user_id="u", budget=200, standing_requests=False
        ).text
        == ""
    )
    # A summary is built from the opening of many turns, whatever they share with the question.
    summary = memory.search("Summarize everything so far.", user_id="u", budget=200)
    assert len(summary.turns) > 5 and summary.tokens > 150


# ---------------------------------------------------------------- with a scorer


def prefers_taxis(query, texts):
    return [5.0 if "taxi" in text else -5.0 for text in texts]


def test_a_scorer_decides_among_the_turns_it_reads():
    memory = _history()
    question = "How is my sister getting from the airport?"
    context = memory.search(question, user_id="u", budget=400, relevance=prefers_taxis)
    assert "airport taxi" in context.text and context.tokens <= 400
    # A scorer's scores only compare with each other, so its candidates all pass with no floor (an off-topic
    # question still gets the ones it scored best). A floor keeps the ones near the best.
    assert len(context.turns) > 3
    best = memory.search(
        question, user_id="u", budget=400, relevance=prefers_taxis, min_relevance=0.9
    )
    # ... of each pool: the one user turn the scorer likes, and the reply it liked least badly.
    assert [turn.item.content for turn in best.turns if turn.item.role == "user"] == [
        "My sister Ana lands on the 14th, so book the airport taxi for her."
    ]
    assert len(best.turns) == 2
    # Turns the scorer never read (it reads the strongest candidates) and that share no word are not added.
    seen = []

    def reads_three(query, texts):
        seen.append(len(texts))
        return [1.0] * len(texts)

    from llmslim.memory import _turns

    few = Memory(clock=clock)
    things = "kettle ladder marble anchor violin lantern saddle compass thimble walnut".split()
    for day in range(30):
        few.add(
            f"Note {day}: the {things[day % 10]} is next to the {things[(day * 3 + 1) % 10]} in room {day * 11}.",
            user_id="u",
            timestamp=T0 + timedelta(days=day),
        )
    saved = _turns.RERANK_USER
    _turns.RERANK_USER = 3
    try:
        read = few.search(OFF_TOPIC, user_id="u", budget=400, relevance=reads_three)
        filled = few.search(OFF_TOPIC, user_id="u", budget=400, relevance=reads_three, fill=True)
    finally:
        _turns.RERANK_USER = saved
    assert seen == [3, 3] and len(read.turns) == 3 and len(filled.turns) > 10


# ---------------------------------------------------------------- contractions and question words


def test_contractions_are_split_so_their_parts_are_stop_words():
    assert focus.terms("What's the capital of Australia?") == ["capital", "australia"]
    assert focus.terms("Where's my passport, and who's got the keys?") == ["passport", "got", "key"]
    assert focus.terms("I don't think it's done; they've said we'll see.") == [
        "think",
        "said",
        "see",
    ]
    assert focus.terms("She can't, he won't, I couldn't, you shouldn't, it isn't.") == []
    # Typed without the apostrophe, or with a typographic one.
    assert focus.terms("whats the plan, dont you know? im sure thats it") == ["plan", "know", "sur"]
    assert focus.terms("What’s the plan?") == ["plan"]
    # A possessive matches the name it belongs to.
    assert focus.terms("Caroline's dog") == focus.terms("Caroline dog") == ["carolin", "dog"]
    # Question words and auxiliaries are not terms.
    words = (
        "what which who whom whose when where why how do does did have has had is are was were am be been can could "
        "should would will shall may might must"
    )
    assert focus.terms(words) == []
    # Dots still join a word: versions, domains and abbreviations stay whole.
    assert focus._words("node.js 3.5 example.com e.g") == ["node.js", "3.5", "example.com", "e.g"]


def test_whats_x_does_not_match_every_turn_that_says_whats():
    memory = Memory(clock=clock)
    for day in range(40):
        memory.add(
            [
                {
                    "role": "user",
                    "content": f"What's on the menu for day {day}? I'd like something warm.",
                },
                {
                    "role": "assistant",
                    "content": f"What's planned for day {day}: lentil soup and flatbread.",
                },
            ],
            user_id="u",
            run_id=f"day-{day}",
            timestamp=T0 + timedelta(days=day),
        )
    memory.add(
        "Canberra trip: I'm flying out on the 3rd.", user_id="u", timestamp=T0 + timedelta(days=41)
    )
    assert memory.search(OFF_TOPIC, user_id="u", budget=300).text == ""
    assert memory.search("What's that?", user_id="u", budget=300).text == ""
    context = memory.search("What's the date of my Canberra trip?", user_id="u", budget=300)
    assert [turn.item.content for turn in context.turns] == [
        "Canberra trip: I'm flying out on the 3rd."
    ]


def test_joined_contractions_can_be_switched_back_on(monkeypatch):
    monkeypatch.setattr(focus, "SPLIT_CONTRACTIONS", False)
    focus._cached_terms.cache_clear()
    try:
        assert focus.terms("What's the capital of Australia?") == ["what'", "capital", "australia"]
        assert focus.terms("Caroline's dog") == ["caroline'", "dog"]
    finally:
        focus._cached_terms.cache_clear()


# ---------------------------------------------------------------- shares


CHORES = ("photo archive", "mail store", "wiki", "build cache", "billing ledger", "audit trail")


def _agent_history(**options):
    """A user, long replies that go over the question's words again and again, and a task log kept as tool turns:
    one line a day, one of which holds the fact."""
    memory = Memory(clock=clock, **options)
    for day in range(30):
        chore = CHORES[day % len(CHORES)]
        outcome = "backup failed: disk full on nas-2" if day == 17 else "backup ok"
        memory.add(
            [
                {
                    "role": "user",
                    "content": f"Day {day}: run the backup of the {chore}, then tell me about item {day * 7}.",
                },
                {
                    "role": "assistant",
                    "content": " ".join(
                        f"Point {k} for day {day}: when a backup of the photo archive failed, check the disk and "
                        f"run the failed backup of the photo archive again with plan {day}-{k}."
                        for k in range(6)
                    ),
                },
                {"role": "tool", "content": f"task log day {day}: {outcome}"},
            ],
            user_id="u",
            run_id=f"day-{day}",
            timestamp=T0 + timedelta(days=day),
        )
    return memory


LOG_QUESTION = "Which backup of the photo archive failed, and why?"
LOG_FACT = "task log day 17: backup failed: disk full on nas-2"


def test_shares_give_a_task_log_room_at_the_same_budget():
    memory = _agent_history()
    budget = 400
    default = memory.search(LOG_QUESTION, user_id="u", budget=budget)
    # The log line is ranked with the replies, which say "backup", "photo archive" and "failed" many times each:
    # they take the room, and the one line that holds the answer is left out.
    assert LOG_FACT not in default.text and "tool" not in {t.item.role for t in default.turns}
    shared = memory.search(
        LOG_QUESTION, user_id="u", budget=budget, shares={"user": 0.4, "tool": 0.2}
    )
    assert LOG_FACT in shared.text and shared.tokens <= budget
    assert {turn.item.role for turn in shared.turns} == {"user", "assistant", "tool"}
    # Set on the memory, and by the names other frameworks use for a role.
    assert (
        _agent_history(shares={"human": 0.4, "function": 0.2})
        .search(LOG_QUESTION, user_id="u", budget=budget)
        .text
        == shared.text
    )


def test_default_shares_are_unchanged_and_only_user_can_be_set_alone():
    memory = _agent_history()
    plain = memory.search(LOG_QUESTION, user_id="u", budget=400)
    assert memory.search(LOG_QUESTION, user_id="u", budget=400, shares={"user": 0.55}).text == (
        plain.text
    )
    assert memory.search(LOG_QUESTION, user_id="u", budget=400, shares={}).text == plain.text
    # A smaller share for user turns leaves more for everything else, as USER_SHARE did.
    fewer = memory.search(LOG_QUESTION, user_id="u", budget=400, shares={"user": 0.1})
    users = [len([t for t in c.turns if t.item.role == "user"]) for c in (plain, fewer)]
    assert users[1] < users[0]


def test_a_pool_with_a_share_is_explained_under_its_role():
    memory = _agent_history()
    explanation = memory.search(
        LOG_QUESTION,
        user_id="u",
        budget=400,
        shares={"user": 0.4, "tool": 0.2},
        explain=True,
    ).explanation
    pools = {turn.role: turn.pool for turn in explanation.turns}
    assert pools == {"user": "user", "assistant": "reply", "tool": "tool"}
    log = [turn for turn in explanation.turns if turn.role == "tool"]
    assert {c.pool for turn in log for c in turn.candidates} == {"tool"}
    assert sorted(c.rank for turn in log for c in turn.candidates) == list(range(1, 31))
    assert explanation.user_room == int(400 * 0.4)
    # Without shares for it, a tool turn is in the reply pool, as before.
    plain = memory.search(LOG_QUESTION, user_id="u", budget=400, explain=True).explanation
    assert {turn.pool for turn in plain.turns} == {"user", "reply"}


@pytest.mark.parametrize(
    "shares, error, message",
    [
        ({"log": 0.2}, ValueError, "unknown role 'log'"),
        ({3: 0.2}, ValueError, "unknown role 3"),
        ({"tool": 1.2}, ValueError, "must be a number from 0 to 1"),
        ({"tool": -0.1}, ValueError, "must be a number from 0 to 1"),
        ({"tool": "half"}, ValueError, "must be a number from 0 to 1"),
        ({"tool": True}, ValueError, "must be a number from 0 to 1"),
        ({"tool": 0.5}, ValueError, r"add up to 1.05, more than 1 \(user turns keep 0.55"),
        ({"user": 0.6, "assistant": 0.3, "tool": 0.2}, ValueError, "add up to 1.1, more than 1$"),
        ({"tool": 0.2, "function": 0.2}, ValueError, "'tool' is given twice"),
        ([("tool", 0.2)], TypeError, "shares must be a mapping"),
    ],
)
def test_shares_that_make_no_sense_are_refused(shares, error, message):
    with pytest.raises(error, match=message):
        Memory(shares=shares)
    with pytest.raises(error, match=message):
        _agent_history().search(LOG_QUESTION, user_id="u", budget=400, shares=shares)


def test_shares_that_add_up_to_one_use_the_whole_budget_between_them():
    memory = _agent_history(fill=True)
    shares = {"user": 0.55, "assistant": 0.2, "tool": 0.25}
    context = memory.search(LOG_QUESTION, user_id="u", budget=600, shares=shares)
    assert 560 < context.tokens <= 600 and LOG_FACT in context.text
    assert {turn.item.role for turn in context.turns} == {"user", "assistant", "tool"}


def test_a_later_statement_does_not_come_along_with_a_turn_that_is_only_recent():
    # With nothing to match on, the strongest piece is just the most recent one. The user's later turn on its subject
    # is linked to it, and that link alone must not make the turn bear on the question.
    from llmslim.memory import _turns

    memory = Memory(clock=clock)
    for day in range(30):
        memory.add(
            f"Day {day}: the weather was mild and we walked by the river for an hour.",
            user_id="u",
            timestamp=T0 + timedelta(days=day),
        )
    memory.add(
        [
            {"role": "user", "content": "Is the Zephyrine build green?"},
            {"role": "assistant", "content": "The Zephyrine build failed on the Quillon runner."},
            {"role": "user", "content": "Retry the Zephyrine build on the Quillon runner."},
        ],
        user_id="u",
        timestamp=T0 + timedelta(days=31),
    )
    for day in range(32, 40):
        memory.add(
            f"Day {day}: the weather was mild and we walked by the river for an hour.",
            user_id="u",
            timestamp=T0 + timedelta(days=day),
        )
    linked = []
    link_later = _turns.link_later

    def spy(turns, user, other):
        link_later(turns, user, other)
        linked.extend(piece for piece in user if piece.focus)

    _turns.link_later, saved = spy, link_later
    try:
        nothing = memory.search("And then?", user_id="u", budget=200)
        filled = memory.search("And then?", user_id="u", budget=200, fill=True)
    finally:
        _turns.link_later = saved
    assert linked and not any(piece.matched for piece in linked)
    assert nothing.text == "" and "Quillon runner" in filled.text


# ---------------------------------------------------------------- with a token counter and a screened store


def _words(text):
    return len(text.split())


@pytest.mark.parametrize("counter", [_words, "claude-sonnet-4-5"], ids=["function", "model"])
def test_the_floor_and_shares_work_with_a_token_counter_and_a_screened_store(counter):
    # The store screens what it is given (the default), budgets are counted by the caller's counter, and the floor,
    # fill and shares decide what comes back, all in one memory.
    memory = _agent_history(token_counter=counter, shares={"user": 0.4, "tool": 0.2})
    added = memory.add(
        "The wifi password is kite-ember-42 and the backup of the photo archive runs at two.",
        user_id="u",
        run_id="day-3",
        timestamp=T0 + timedelta(days=3, hours=1),
    )
    assert [finding.kind for finding in added.screened[0].findings] == ["password"]
    budget = 300 if counter is _words else 500
    count = _words if counter is _words else None

    def within(context):
        from llmslim.tokens import token_counter_for

        counted = (count or token_counter_for(counter))(context.text) if context.text else 0
        return context.tokens == counted <= budget

    nothing = memory.search(OFF_TOPIC, user_id="u", budget=budget)
    assert nothing.text == "" and nothing.tokens == 0 and nothing.history_tokens > budget
    shared = memory.search(LOG_QUESTION, user_id="u", budget=budget)
    assert LOG_FACT in shared.text and within(shared) and "kite-ember-42" not in shared.text
    assert {turn.item.role for turn in shared.turns} == {"user", "assistant", "tool"}
    filled = memory.search(OFF_TOPIC, user_id="u", budget=budget, fill=True)
    assert within(filled) and filled.tokens > budget * 0.8
    floored = memory.search(LOG_QUESTION, user_id="u", budget=budget, min_relevance=1)
    assert within(floored) and 0 < len(floored.turns) < len(shared.turns)
    # The masked turn is found by the words around the value, and shows the mark, never the value.
    wifi = memory.search("What is the wifi password?", user_id="u", budget=budget)
    assert "[REDACTED:password]" in wifi.text and "kite-ember-42" not in wifi.text and within(wifi)
    # One call can count with another counter and still use the memory's shares and floor.
    other = memory.search(
        LOG_QUESTION, user_id="u", budget=120, token_counter=_words, min_relevance=0
    )
    assert other.tokens == _words(other.text) <= 120
