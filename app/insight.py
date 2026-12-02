"""Read-only views of the learner's data, for answering questions about progress.

These return raw facts (item state, the attempt log, where the learner stands against each
rule) and leave the reasoning to Claude. The rules themselves are described in the server
instructions.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app import settings
from app.curriculum import POS_NEEDS, Curriculum
from app.db import Database
from app.engine import LEVEL_NAMES, PRODUCING, ItemState, Learner, local_day
from app.models import (
    AttemptInfo,
    Condition,
    DayForecast,
    FunctionInfo,
    GrammarInfo,
    HistoryResult,
    ItemInfo,
    ItemResult,
    ItemsResult,
    SchedulerStatus,
    SessionInfo,
    StageInfo,
)
from app.planner import Planner

SPEAKING = ", ".join(sorted(PRODUCING))


def local_time(at: datetime) -> str:
    return at.astimezone(settings.TIMEZONE).strftime("%Y-%m-%d %H:%M")


def _days(n: int) -> str:
    return f"{n} more different day" + ("" if n == 1 else "s")


class Insight:
    def __init__(self, curriculum: Curriculum, db: Database, learner: Learner, planner: Planner):
        self.cur = curriculum
        self.db = db
        self.learner = learner
        self.planner = planner

    # ----- get_items -----

    def items(self, now: datetime, kind: str | None = None, state: str | None = None) -> ItemsResult:
        """Every word, set phrase and grammar pattern. state filters by state name, or "locked"."""
        L, cur = self.learner, self.cur
        queue = {i: n for n, i in enumerate(self.planner.new_material(now, uncapped=True).new_items, start=1)}
        out: list[ItemInfo] = []
        for table in (cur.grammar, cur.phrases, cur.words):
            for item_id, item in table.items():
                if kind and item.kind != kind:
                    continue
                st = L.items.get(item_id)
                info_state = LEVEL_NAMES[st.level] if st else "locked"
                if state and state != info_state:
                    continue
                info = ItemInfo(id=item_id, kind=item.kind, name=self.planner.name(item_id), unlocked=st is not None)
                if st:
                    self._fill_unlocked(info, st, now)
                else:
                    info.waiting_for = self.waiting_for(item_id)
                    info.queue_position = queue.get(item_id)
                out.append(info)
        return ItemsResult(count=len(out), items=out)

    def _fill_unlocked(self, info: ItemInfo, st: ItemState, now: datetime) -> None:
        info.state = LEVEL_NAMES[st.level]
        info.first_seen = local_day(st.first_at).isoformat()
        info.attempts, info.lapses = st.attempts, st.lapses
        if st.last_at:
            info.last_practised = local_time(st.last_at)
        info.last_mode, info.last_outcome = st.last_mode, st.last_outcome
        info.remembered_now = round(self.learner.retrievability(st.item_id, now), 2)
        if st.card.stability is not None:
            info.stability_days = round(st.card.stability, 1)
        info.due = local_day(st.card.due).isoformat()
        info.to_move_up = self.to_move_up(st, now)

    def to_move_up(self, st: ItemState, now: datetime) -> str:
        if st.level == 0:
            missing = []
            if not st.hear_ok_days:
                missing.append("a correct hear exercise")
            if not st.cued_ok_days:
                missing.append("a cued exercise that isn't wrong")
            text = " and ".join(missing) + ", on a day after the day it was introduced"
            if local_day(now) == local_day(st.first_at):
                text += " (results on its first day don't count)"
            return text
        if st.level == 1:
            return f"A correct speaking exercise ({SPEAKING}) on {_days(2 - len(st.say_days))}."
        if st.level == 2:
            return f"A correct speaking exercise ({SPEAKING}) on {_days(2 - len(st.free_days))}."
        return "Nothing: this is the top state."

    def waiting_for(self, item_id: str) -> str:
        L, cur = self.learner, self.cur
        item = cur.item(item_id)
        if item.kind == "grammar":
            if item.stage == 0:
                return "Starter (Stage 0) patterns come in one a day, in order."
            if not L.stage_open(item.stage):
                return f"Stage {item.stage} opens when every Stage {item.stage - 1} pattern reaches 'produces with help'."
            short = [self.planner.name(n) for n in item.needs if L.level(n) < 2]
            if short:
                return "Needs " + ", ".join(short) + " to reach 'produces with help' first."
            in_flight = L.grammar_in_flight()
            if in_flight:
                names = ", ".join(self.planner.name(g) for g in in_flight)
                return f"One new grammar pattern at a time: waiting for {names} to reach 'produces with help'."
        elif item.kind == "word":
            if not L.word_allowed(item_id):
                needed = cur.grammar_by_label(POS_NEEDS[item.pos])
                return f"Needs the grammar pattern {self.planner.name(needed.id)} before {item.pos}s can be used."
        elif item.kind == "phrase":
            f = cur.functions[item.function]
            if not L.function_open(f):
                return f"Its function, {f.label} {f.name}, isn't open yet."
        return "Nothing but its turn: it unlocks when new items are allowed and it reaches the front of the queue."

    # ----- get_history -----

    def history(self, now: datetime, days: int) -> HistoryResult:
        since_day = local_day(now) - timedelta(days=days - 1)
        reviews = [r for r in self.db.reviews() if local_day(r.at) >= since_day]
        attempts = [
            AttemptInfo(
                at=local_time(r.at),
                session_id=r.session_id,
                mode=r.mode,
                sentence_fa=r.sentence_fa,
                items=[ItemResult(id=i, name=self._name(i), outcome=o) for i, o in r.items],
                function=self.cur.functions[r.function_id].name if r.function_id in self.cur.functions else None,
                error_note=r.error_note,
            )
            for r in reviews
        ]
        by_session: dict[int, list[datetime]] = {}
        for r in reviews:
            by_session.setdefault(r.session_id, []).append(r.at)
        sessions = [
            SessionInfo(
                id=s.id,
                started_at=local_time(s.started_at),
                minutes=round((max(by_session.get(s.id, [s.started_at])) - s.started_at).total_seconds() / 60, 1),
                attempts=len(by_session.get(s.id, [])),
            )
            for s in self.db.sessions()
            if local_day(s.started_at) >= since_day and s.id in by_session
        ]
        return HistoryResult(since=since_day.isoformat(), sessions=sessions, attempts=attempts)

    def _name(self, item_id: str) -> str:
        return self.planner.name(item_id) if self.cur.item(item_id) else item_id

    # ----- get_scheduler_status -----

    def scheduler_status(self, now: datetime) -> SchedulerStatus:
        L, cur = self.learner, self.cur
        gate = L.gate(now)
        budget = settings.BUDGET_MINUTES * 60
        graded = sum(a.outcome is not None for a in L.attempts)
        new_today = L.new_today(now)
        conditions = [
            Condition(
                name="review load",
                passes=gate.forecast_seconds < gate.load_limit_seconds,
                value=round(gate.forecast_seconds / 60, 1),
                limit=round(settings.LOAD_SHARE * budget / 60, 1),
                note="Average minutes a day of reviews already scheduled over the next 7 days.",
            ),
            Condition(
                name="accuracy",
                passes=gate.accuracy is None or gate.accuracy >= settings.ACCURACY_FLOOR,
                value=gate.accuracy,
                limit=settings.ACCURACY_FLOOR,
                note=(
                    f"Share of the last {settings.ACCURACY_WINDOW} graded attempts that weren't wrong "
                    f"({min(graded, settings.ACCURACY_WINDOW)} counted so far; it applies from "
                    f"{settings.ACCURACY_MIN_ATTEMPTS})."
                ),
            ),
            Condition(
                name="new items today",
                passes=len(new_today) < settings.NEW_ITEMS_PER_DAY,
                value=len(new_today),
                limit=settings.NEW_ITEMS_PER_DAY,
                note="New items introduced today, all kinds together. Lower limits can apply; see the rules.",
            ),
        ]
        allowed = self.planner.new_material(now).new_items
        upcoming = [i for i in self.planner.new_material(now, uncapped=True).new_items if i not in allowed]

        today = local_day(now)
        per_day = [0] * 14
        for i, st in L.items.items():
            if cur.is_schedulable(i):
                offset = max(0, (local_day(st.card.due) - today).days)
                if offset < 14:
                    per_day[offset] += 1
        spa, ipa = L.seconds_per_attempt(), L.items_per_attempt()
        forecast = [
            DayForecast(date=(today + timedelta(days=d)).isoformat(), reviews_due=n, minutes=round(n / ipa * spa / 60, 1))
            for d, n in enumerate(per_day)
        ]

        stages = []
        for stage in sorted({g.stage for g in cur.grammar.values()}):
            stages.append(StageInfo(
                stage=stage,
                open=L.stage_open(stage),
                grammar=[
                    GrammarInfo(
                        name=self.planner.name(g.id),
                        stage=g.stage,
                        state=LEVEL_NAMES[L.level(g.id)] if L.unlocked(g.id) else None,
                        needs=[self.planner.name(n) for n in g.needs],
                    )
                    for g in cur.grammar.values() if g.stage == stage
                ],
            ))

        functions = []
        for f in cur.functions.values():
            fs = L.functions[f.id]
            info = FunctionInfo(
                name=f"{f.label} {f.name}",
                status="done" if fs.done_at else ("open" if L.function_open(f) else "not yet"),
                needs=[self.planner.name(g) for g in f.needs],
                mission=f.mission.strip(),
                mission_ready=L.mission_ready(f, now),
            )
            if fs.done_at:
                info.done_on = local_day(fs.done_at).isoformat()
                info.checks_passed = fs.checks_passed
                info.next_check = local_day(fs.next_check).isoformat() if fs.next_check else None
            functions.append(info)

        return SchedulerStatus(
            now=local_time(now),
            stage=L.current_stage(),
            new_material_allowed=all(c.passes for c in conditions),
            conditions=conditions,
            new_today=[self.planner.name(i) for i in new_today],
            still_allowed_today=[self.planner.name(i) for i in allowed],
            next_in_line=[self.planner.name(i) for i in upcoming[:10]],
            grammar_in_progress=[self.planner.name(g) for g in L.grammar_in_flight()],
            seconds_per_attempt=round(spa, 1),
            items_per_attempt=round(ipa, 1),
            due_now=len(L.due_items(now)),
            forecast=forecast,
            stages=stages,
            functions=functions,
        )
