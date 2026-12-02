"""Farsi practice MCP server.

The MCP endpoint is served at /mcp/<MCP_SECRET>. The secret path is the only auth,
so keep the full URL private (it lives in your claude.ai connector settings).
"""

from __future__ import annotations

import logging
import os
import sys
import threading

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from app import curriculum, settings
from app.db import Database
from typing import Literal

from app.models import HistoryResult, ItemsResult, LogAttemptResult, SchedulerStatus, Missed, Mode, ProgressResult, SkipResult, StartSessionResult
from app.practice import Practice

log = logging.getLogger("farsi")

INSTRUCTIONS = """\
Tools for practising spoken colloquial Persian (Farsi) by voice. The server decides what to practise \
and when; you turn its plan into natural spoken exchanges and grade what the learner says.

- Call start_session first in every practice conversation. It returns the first exercise. Run it, wait for \
the learner's answer, then call log_attempt, which returns the next exercise. Always exactly one exercise at \
a time. If an exercise doesn't work in the moment, call skip_exercise for a different one.
- Go slowly. Persian is hard work for the learner. Say one short Persian sentence at a time, then stop and \
let them answer. Don't stack several prompts or race on to the next exercise. When a word is new, say it \
clearly, twice. A short "آفرین" or a quick correction is enough feedback before moving on.
- Persian script, always. Every Persian word you say or write goes in Persian script (سلام, never "salâm"): \
in example sentences, cues, hints, models, corrections, role-plays and feedback, even a single word in the \
middle of an English sentence. Voice mode pronounces Persian script correctly and mangles Latin letters. \
English is only for meanings, instructions and setting a scene. Use Latin letters for Persian only if the \
learner explicitly asks for a transliteration, and only for that answer.
- Use colloquial Tehrani forms (میرم, not می‌روم).
- Build sentences from the exercise's target, its include list and its easy_words, plus the session's \
known_vocabulary from start_session (the learner's best-known words and set phrases). Avoid other Persian \
words; if you need one, give its meaning. Use only the learner's known grammar, plus the target.
- One hard thing per sentence: the target is what's being tested. Keep everything else easy.
- Never decide that something new is unlocked; only the server does that.
- Never name a grammar pattern ("ezâfe", "subjunctive") to the learner unless they ask.
- Ask each exercise inside the current scene, not as a bare prompt. When an exercise carries new_scene, \
bridge to it in a sentence ("Later that evening, at your aunt's…").
- New items come back several times in a session on purpose (new_step says which time). Keep their \
sentences especially short and simple. Keep your own talk brief; the learner should be speaking most of \
the time.

How progress works. Use these rules, with get_items, get_history and get_scheduler_status, to answer the \
learner's questions about their progress, what unlocks next and what's holding them back. Explain in plain \
language; never name grammar patterns to the learner unless they ask.
- Items are words, set phrases and grammar patterns. An item is locked until the server introduces it. Each \
introduced item has a state: introduced, recognizes, produces with help, produces freely. Results on the day \
an item is introduced don't change its state. After that: introduced moves to recognizes with a correct hear \
exercise and a cued exercise that isn't wrong, both on later days. Recognizes moves to produces with help \
after correct speaking exercises (say, situation, respond or mission) on two different days, and produces \
with help moves to produces freely the same way. A wrong answer drops an item one state and clears its \
progress toward the next.
- Reviews are scheduled by a memory model (FSRS) that aims for {retention:.0%} recall. Each review pushes an \
item's next due date further out when it goes well and pulls it in when it doesn't. Due items are practised \
most-at-risk first.
- New items are allowed only while all of these hold: the reviews already scheduled for the next 7 days average \
under {load_minutes:g} minutes a day ({load_share:.0%} of the {budget}-minute daily budget); at least \
{floor:.0%} of the last {window} graded attempts weren't wrong (this applies once there are {min_attempts}; \
an attempt counts by its worst item, ignoring items on their first day); and fewer than {per_day} new items \
so far today. The day's count can be lower: it shrinks when the load is close to its limit, it's at most \
{stage0_cap} until every starter (Stage 0) grammar \
pattern reaches produces with help, and at most {grammar_cap} new words and \
phrases on a day a new grammar pattern starts.
- Grammar patterns come in stages. Stage 0 patterns start one a day, in order. A stage opens when every pattern \
in the stage before reaches produces with help. After Stage 0, only one new grammar pattern is learned at a \
time: the next waits until the current one reaches produces with help, and until the patterns it needs have \
too. A word can't come in until the grammar pattern its part of speech needs is introduced.
- New items are picked in this order: greeting and thanking phrases on day one, then set phrases and core words \
of open functions, then words about food, family and travel, then the most common words first.
- Functions are things to do in Persian, such as ordering food. A function opens when the first stage it \
needs opens. Its mission (a role-play) is ready when its grammar patterns reach produces with help and its \
set phrases and core words reach recognizes. Passing the mission marks the function done; it's checked again \
after {checks} days.
""".format(
    retention=settings.TARGET_RETENTION,
    load_minutes=settings.LOAD_SHARE * settings.BUDGET_MINUTES,
    load_share=settings.LOAD_SHARE,
    budget=settings.BUDGET_MINUTES,
    floor=settings.ACCURACY_FLOOR,
    window=settings.ACCURACY_WINDOW,
    min_attempts=settings.ACCURACY_MIN_ATTEMPTS,
    per_day=settings.NEW_ITEMS_PER_DAY,
    stage0_cap=settings.MAX_NEW_PER_DAY_STAGE_0,
    grammar_cap=settings.MAX_NEW_ON_GRAMMAR_DAY,
    checks=", ".join(map(str, settings.MISSION_CHECK_DAYS[:-1])) + f" and {settings.MISSION_CHECK_DAYS[-1]}",
)

RUBRIC = """\
Log one attempt after every exercise. This is how the server learns what the learner knows, so grade the \
same way every time.

Speech-to-text. You only see a speech-to-text transcript of the learner's Persian, and it is often poor: \
words come out misspelled, split, merged, in Latin letters or as similar-sounding English words. Grade what \
the learner most likely said, not the transcript. If the transcript plausibly sounds like the right answer, \
treat it as what they said. You don't need to point out transcription errors to the learner. If you \
really can't tell whether they said the right thing, ask once, briefly, in Persian script ("گفتی «دارم»؟"), and \
grade on their answer: a yes counts as if they had said it, with no penalty.

Modes. Use the exercise's mode. For repeat, grade whether they repeated it intelligibly. For hear, grade the \
meaning they gave. For cued, say and situation, grade the Persian they produced. For respond, grade both \
halves: an item in your line goes in missed if they misunderstood it, and an item in their reply goes in \
missed if they said it wrong. In situation and respond, if the learner answers well without the target, say \
so and nudge once toward it by meaning ("now say it more politely"); a target used after the nudge is \
helped, and one still missing after you model it is wrong. Grade a mission the same way as respond, across \
the whole role-play, and log it as one attempt with mode "mission" and the function id.

Outcomes.
- correct: the meaning is right and the target is used correctly, with no hint. Transcription errors \
don't count against the learner.
- helped: the learner got there after a hint, a repeat or a partial model, or the answer was close but with \
one small slip. If you asked them to confirm and still can't tell, use helped and write "transcript unclear" \
in error_note.
- wrong: the learner didn't understand or couldn't produce it, or used a different grammar pattern from the \
target (for example present instead of past).

Credit. List the ids of every word, set phrase and grammar pattern the sentence actually exercised, from the \
exercise's target, include and easy_words. Put each item that \
caused a problem in missed, with its own outcome, helped or wrong. Every listed item not in missed is credited \
correct. Describe any error in error_note in a few words, such as "used present instead of past". The missed \
list matters most: without it, one wrong ending would mark every word in the sentence as failed.
"""


SECRET = os.environ.get("MCP_SECRET", "")

mcp = MCPServer(name="farsi-practice", version="0.2.0", instructions=INSTRUCTIONS)
_practice: Practice | None = None
_lock = threading.Lock()


def practice() -> Practice:
    if _practice is None:
        raise RuntimeError("server not initialised")
    return _practice


@mcp.tool(
    description=(
        "Start a practice session. Call this first in every practice conversation. Returns a short summary, "
        "the learner's known grammar and vocabulary, the new items this session may introduce, and the first "
        "exercise."
    )
)
def start_session() -> StartSessionResult:
    with _lock:
        return practice().start_session()


@mcp.tool(description="Rarely needed: set the current exercise aside without logging it and get a different one.")
def skip_exercise() -> SkipResult:
    with _lock:
        return practice().skip_exercise()


@mcp.tool(description=RUBRIC)
def log_attempt(
    sentence_fa: str,
    mode: Mode,
    words: list[str] | None = None,
    phrases: list[str] | None = None,
    grammar: list[str] | None = None,
    missed: list[Missed] | None = None,
    function: str | None = None,
    error_note: str | None = None,
) -> LogAttemptResult:
    """sentence_fa is the Persian sentence (or, for a mission, the key line) in Persian script."""
    with _lock:
        return practice().log_attempt(sentence_fa, mode, words, phrases, grammar, missed, function, error_note)


@mcp.tool(description="How the learner is doing: items by state, shaky items, functions open and done, accuracy. Call it when the learner asks about their progress.")
def get_progress() -> ProgressResult:
    with _lock:
        return practice().get_progress()


@mcp.tool(
    description=(
        "Every word, set phrase and grammar pattern, with what the server knows about it: state, attempts, "
        "lapses, last result, how likely it is to be remembered now, when it's due, and what it needs to move "
        "up. Locked items say why they're locked and their place in the unlock queue. Filter by kind, or by "
        "state (one of the four states, or \"locked\")."
    )
)
def get_items(
    kind: Literal["word", "phrase", "grammar"] | None = None,
    state: Literal["introduced", "recognizes", "produces with help", "produces freely", "locked"] | None = None,
) -> ItemsResult:
    with _lock:
        return practice().get_items(kind, state)


@mcp.tool(
    description=(
        "The practice log for the last `days` days (default 14): every attempt with its exercise type, Persian "
        "sentence, each item's result and the grading note, plus one line per session with its length."
    )
)
def get_history(days: int = 14) -> HistoryResult:
    with _lock:
        return practice().get_history(days)


@mcp.tool(
    description=(
        "Where the learner stands against the rules right now: each unlock condition with its current value and "
        "limit, today's new items and what's next in line, grammar in progress, the reviews due each day for the "
        "next 14 days with estimated minutes, the stages, and the functions with their missions."
    )
)
def get_scheduler_status() -> SchedulerStatus:
    with _lock:
        return practice().get_scheduler_status()


def build_app():
    global _practice
    if len(SECRET) < 32:
        sys.exit("MCP_SECRET must be set to at least 32 random characters (try: openssl rand -hex 24)")
    try:
        cur = curriculum.load(settings.CURRICULUM_DIR)
    except curriculum.CurriculumError as exc:
        sys.exit(str(exc))
    db = Database(settings.DB_PATH)
    _practice = Practice(cur, db)
    log.warning("curriculum %s loaded; replayed %d attempts", cur.version, len(_practice.learner.attempts))
    return mcp.streamable_http_app(
        streamable_http_path=f"/mcp/{SECRET}",
        # Stateless JSON responses: no session affinity needed, which suits Cloud Run.
        stateless_http=True,
        json_response=True,
        # Cloud Run fronts the container with its own hostname; the secret path is the guard.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        host="0.0.0.0",
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(build_app(), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), log_level="info")
