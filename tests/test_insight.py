from app.models import HistoryResult, ItemsResult, Missed, SchedulerStatus
from tests.test_practice import play_session


def test_fresh_learner_has_everything_locked(practice):
    items = practice.get_items()
    assert items.count == len(items.items) > 0
    assert not any(i.unlocked for i in items.items)
    first = min((i for i in items.items if i.queue_position), key=lambda i: i.queue_position)
    assert first.id == "p.salam"
    assert all(i.waiting_for for i in items.items)


def test_items_after_practice(practice, clock):
    play_session(practice, clock)
    salam = next(i for i in practice.get_items(kind="phrase").items if i.id == "p.salam")
    assert salam.unlocked and salam.state == "introduced"
    assert salam.attempts >= 5 and 0 <= salam.remembered_now <= 1
    assert "first day" in salam.to_move_up
    locked = practice.get_items(state="locked").items
    assert locked and not any(i.unlocked for i in locked)
    assert all(i.kind == "grammar" for i in practice.get_items(kind="grammar").items)


def test_level_one_needs_speaking_days(practice, clock):
    play_session(practice, clock)
    st = practice.learner.items["p.salam"]
    st.set_level(1)
    st.say_days.add(clock.now.date())
    assert "1 more different day" in practice.insight.to_move_up(st, clock.now)


def test_history_lists_attempts_and_sessions(practice, clock):
    wrong = lambda ex: [Missed(id=ex.target.id, outcome="wrong")]  # noqa: E731
    play_session(practice, clock, n=3, missed_for=wrong)
    clock.advance(days=20)
    play_session(practice, clock, n=4)
    recent = practice.get_history()
    assert len(recent.sessions) == 1 and len(recent.attempts) == 4
    assert recent.sessions[0].attempts == 4 and recent.sessions[0].minutes > 0
    everything = practice.get_history(days=30)
    assert len(everything.attempts) == 7
    assert any(r.outcome == "wrong" for a in everything.attempts for r in a.items)


def test_scheduler_status(practice, clock):
    s = practice.get_scheduler_status()
    assert [c.name for c in s.conditions] == ["review load", "accuracy", "new items today"]
    assert s.new_material_allowed and s.still_allowed_today and s.next_in_line
    assert len(s.forecast) == 14 and s.stages[0].stage == 0
    play_session(practice, clock)
    s = practice.get_scheduler_status()
    assert s.new_today and s.due_now >= 0
    assert sum(d.reviews_due for d in s.forecast) == sum(1 for i in practice.learner.items)


def test_new_tools_round_trip_through_their_schemas(practice, clock):
    for day in range(6):
        play_session(practice, clock)
        ItemsResult.model_validate(practice.get_items().model_dump())
        HistoryResult.model_validate(practice.get_history().model_dump())
        SchedulerStatus.model_validate(practice.get_scheduler_status().model_dump())
        clock.advance(days=1)
