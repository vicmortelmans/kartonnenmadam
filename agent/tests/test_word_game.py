from app.game.word_game import WordGameEngine


def new_state(max_turns=100, subject="dieren"):
    return WordGameEngine().initial_state(
        players=["A", "B"],
        subject=subject,
        language="nl",
        max_turns=max_turns,
    )


def test_initial_state():
    engine = WordGameEngine()
    state = new_state()
    assert state["status"] == "active"
    assert state["required_letter"] is None
    assert state["order"][state["current_index"]] == "p1"
    assert [p["name"] for p in state["players"]] == ["A", "B"]
    assert engine.start_narration(state).startswith("We spelen")


def test_valid_chain_and_scores():
    engine = WordGameEngine()
    state = new_state()
    result = engine.apply(state, "p1", {"type": "submit_word", "word": "aap"})
    assert result.accepted is True
    assert result.score_delta == 3
    assert result.state["required_letter"] == "p"
    assert result.state["current_index"] == 1
    assert result.state["players"][0]["score"] == 3

    result = engine.apply(
        result.state, "p2", {"type": "submit_word", "word": "poes"}
    )
    assert result.accepted is True
    assert result.score_delta == 4
    assert result.state["required_letter"] == "s"
    assert result.state["players"][1]["score"] == 4


def test_wrong_letter_rejected_and_turn_stays():
    engine = WordGameEngine()
    state = engine.apply(
        new_state(), "p1", {"type": "submit_word", "word": "aap"}
    ).state
    result = engine.apply(state, "p2", {"type": "submit_word", "word": "beer"})
    assert result.accepted is False
    assert "letter p" in result.reason
    assert result.score_delta == 0
    assert result.state["current_index"] == state["current_index"]
    assert result.state["players"][1]["score"] == 0


def test_repeated_word_rejected():
    engine = WordGameEngine()
    state = new_state()
    for player, word in [
        ("p1", "aap"),
        ("p2", "poes"),
        ("p1", "slang"),
        ("p2", "giraf"),
        ("p1", "fazant"),
        ("p2", "tijger"),
        ("p1", "rat"),
        ("p2", "tapir"),
    ]:
        result = engine.apply(
            state, player, {"type": "submit_word", "word": word}
        )
        assert result.accepted is True, result.reason
        state = result.state
    result = engine.apply(state, "p1", {"type": "submit_word", "word": "rat"})
    assert result.accepted is False
    assert "al gebruikt" in result.reason


def test_word_outside_bank_rejected():
    engine = WordGameEngine()
    result = engine.apply(
        new_state(), "p1", {"type": "submit_word", "word": "computer"}
    )
    assert result.accepted is False
    assert "woordenlijst" in result.reason


def test_not_current_player_rejected():
    engine = WordGameEngine()
    result = engine.apply(
        new_state(), "p2", {"type": "submit_word", "word": "aap"}
    )
    assert result.accepted is False
    assert "niet aan de beurt" in result.reason


def test_pass_and_end():
    engine = WordGameEngine()
    state = engine.apply(
        new_state(), "p1", {"type": "submit_word", "word": "aap"}
    ).state
    result = engine.apply(state, "p2", {"type": "pass"})
    assert result.accepted is True
    assert result.reason == "pas"
    assert result.state["current_index"] == 0
    result = engine.apply(result.state, "p1", {"type": "end_game"})
    assert result.accepted is True
    assert result.state["status"] == "finished"
    assert result.state["winners"] == ["p1"]


def test_max_turns_finishes_game():
    engine = WordGameEngine()
    result = engine.apply(
        new_state(max_turns=1), "p1", {"type": "submit_word", "word": "aap"}
    )
    assert result.state["status"] == "finished"
    assert result.state["winners"] == ["p1"]


def test_unknown_subject_is_mechanical_only():
    engine = WordGameEngine()
    state = new_state(subject="xyz")
    result = engine.apply(
        state, "p1", {"type": "submit_word", "word": "Café"}
    )
    assert result.accepted is True
    assert result.state["required_letter"] == "e"
    assert result.state["has_word_bank"] is False


def test_free_choice_when_no_candidate_for_letter():
    engine = WordGameEngine()
    state = new_state(subject="beroepen")
    result = engine.apply(
        state, "p1", {"type": "submit_word", "word": "arts"}
    )
    assert result.accepted is True
    assert result.state["required_letter"] is None
    assert result.state["free_choice"] is True
    assert "nieuw woord" in result.narration

