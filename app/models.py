"""Typed shapes of everything the tools return.

The MCP SDK publishes these as each tool's outputSchema and validates every response against
them. extra="forbid" means a field the planner adds by mistake fails loudly instead of
reaching Claude.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer

Mode = Literal["repeat", "hear", "cued", "say", "situation", "respond", "mission"]
Outcome = Literal["correct", "helped", "wrong"]
Part = Literal["warm-up", "new", "review", "mission", "extra"]
State = Literal["introduced", "recognizes", "produces with help", "produces freely"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_serializer(mode="wrap")
    def _drop_unset_optionals(self, handler):
        """Leave out optional fields that are None, so Claude isn't handed a wall of nulls."""
        data = handler(self)
        fields = type(self).model_fields
        return {k: v for k, v in data.items() if v is not None or fields[k].is_required()}


class Item(Strict):
    """A word, set phrase, grammar pattern or function, described in plain language."""

    id: str = Field(description="Label only: hand it back in log_attempt.")
    kind: Literal["word", "phrase", "grammar", "function"]
    state: State | None = Field(None, description="How well the learner knows it. Absent for new items.")
    # words and set phrases
    fa: str | None = None
    en: str | None = None
    part_of_speech: str | None = None
    forms: dict[str, str] | None = None
    slot: str | None = None
    # grammar patterns and functions
    name: str | None = None
    how: str | None = None
    example: str | None = None
    example_en: str | None = None
    mission: str | None = None
    phrases: list[str] | None = None


class Missed(Strict):
    """An item that caused a problem in an attempt (log_attempt input)."""

    id: str
    outcome: Literal["helped", "wrong"]


class VocabEntry(Strict):
    id: str
    fa: str
    en: str


class Scene(Strict):
    function: str | None = Field(description="The function the scene is built on; null for the neutral scene.")
    function_name: str | None = None
    theme: str
    setting: str


class Exercise(Strict):
    exercise: int | None = Field(None, description="Number of this exercise in the session.")
    part: Part
    mode: Mode
    instruction: str
    target: Item
    include: list[Item] = Field(description="Other due items Claude may work in, most at risk first.")
    include_note: str | None = None
    easy_words: list[VocabEntry] = Field(description="Well-known words and set phrases that fit the scene.")
    function: str | None = None
    carry_with: str | None = None
    note: str | None = None
    new_scene: Scene | None = Field(None, description="Present when this exercise starts a new scene: bridge to it.")
    new_step: str | None = Field(None, description="For a new item: which step of its ladder this is.")


class Summary(Strict):
    curriculum_version: str
    stage: int
    items_by_state: dict[str, int]
    due_today: int
    functions_done: list[str]
    attempts_so_far: int


class StartSessionResult(Strict):
    session_id: int
    summary: Summary
    seconds_left: int
    known_grammar: list[str]
    known_vocabulary: list[VocabEntry] = Field(description="The learner's best-known words and set phrases.")
    grammar_in_flight: list[str]
    new_today: list[str] = Field(description="New items this session may introduce, in order.")
    exercise: Exercise | None = Field(description="The first exercise.")
    note: str


class SkipResult(Strict):
    exercise: Exercise | None
    seconds_left: int


class Logged(Strict):
    id: str
    outcome: Outcome


class MovedUp(Strict):
    item: str
    now: State


class Ignored(Strict):
    id: str
    why: str


class LogAttemptResult(Strict):
    logged: list[Logged]
    moved_up: list[MovedUp]
    seconds_left: int
    mission_passed: bool | None = None
    ignored: list[Ignored] | None = None
    next: Exercise | None = None
    done: str | None = Field(None, description="Present when the session should wrap up.")
    note: str | None = None


class NotYet(Strict):
    count: int
    next_few: list[str]


class FunctionProgress(Strict):
    function: str
    status: Literal["done", "open", "not yet"]
    mission_ready: bool


class ProgressResult(Strict):
    by_state: dict[str, list[str]]
    shaky: list[str]
    not_yet: NotYet
    functions: list[FunctionProgress]
    stage: int
    accuracy_last_50: float | None
    forecast_seconds_per_day: int
    new_material_allowed: bool


# ----- progress data: get_items, get_history, get_scheduler_status -----


class ItemInfo(Strict):
    """Everything the server knows about one word, set phrase or grammar pattern."""

    id: str
    kind: Literal["word", "phrase", "grammar"]
    name: str = Field(description="Persian with its English meaning, or a grammar pattern's label and name.")
    unlocked: bool
    state: State | None = Field(None, description="Absent while locked.")
    first_seen: str | None = Field(None, description="Local date the item was introduced.")
    attempts: int | None = None
    lapses: int | None = Field(None, description="Times it was wrong after its first day.")
    last_practised: str | None = Field(None, description="Local date and time.")
    last_mode: str | None = None
    last_outcome: str | None = None
    remembered_now: float | None = Field(None, description="Memory model's chance (0 to 1) of recalling it right now.")
    stability_days: float | None = Field(None, description="Days until recall would drop to 90% without practice.")
    due: str | None = Field(None, description="Local date it's next due for review.")
    to_move_up: str | None = Field(None, description="What it still needs to reach the next state.")
    waiting_for: str | None = Field(None, description="For a locked item: why it isn't unlocked yet.")
    queue_position: int | None = Field(None, description="For a locked item: its place in the unlock queue (1 = next).")


class ItemsResult(Strict):
    count: int
    items: list[ItemInfo]


class ItemResult(Strict):
    id: str
    name: str
    outcome: Outcome


class AttemptInfo(Strict):
    at: str = Field(description="Local date and time.")
    session_id: int
    mode: Mode
    sentence_fa: str
    items: list[ItemResult]
    function: str | None = None
    error_note: str | None = None


class SessionInfo(Strict):
    id: int
    started_at: str = Field(description="Local date and time.")
    minutes: float = Field(description="From the session's start to its last attempt.")
    attempts: int


class HistoryResult(Strict):
    since: str = Field(description="Local date the history starts on.")
    sessions: list[SessionInfo]
    attempts: list[AttemptInfo]


class Condition(Strict):
    name: str
    passes: bool
    value: float | None = Field(description="The current value; null when there isn't enough data yet.")
    limit: float
    note: str


class DayForecast(Strict):
    date: str
    reviews_due: int = Field(description="Items due that day (today includes overdue ones).")
    minutes: float = Field(description="Estimated practice time for those reviews.")


class GrammarInfo(Strict):
    name: str
    stage: int
    state: State | None = Field(None, description="Absent while locked.")
    needs: list[str] = Field(description="Grammar patterns that must reach 'produces with help' first.")


class StageInfo(Strict):
    stage: int
    open: bool
    grammar: list[GrammarInfo]


class FunctionInfo(Strict):
    name: str
    status: Literal["done", "open", "not yet"]
    needs: list[str] = Field(description="Grammar patterns the function needs.")
    mission: str
    mission_ready: bool
    done_on: str | None = None
    checks_passed: int | None = None
    next_check: str | None = None


class SchedulerStatus(Strict):
    now: str = Field(description="Learner's local date and time.")
    stage: int
    new_material_allowed: bool = Field(description="True when every unlock condition passes.")
    conditions: list[Condition]
    new_today: list[str]
    still_allowed_today: list[str] = Field(description="New items the next session would introduce, in order.")
    next_in_line: list[str] = Field(description="What would unlock after those, in order, once allowed.")
    grammar_in_progress: list[str]
    seconds_per_attempt: float
    items_per_attempt: float
    due_now: int
    forecast: list[DayForecast]
    stages: list[StageInfo]
    functions: list[FunctionInfo]
