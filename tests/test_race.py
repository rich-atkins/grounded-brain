import race


def test_locked_writers_lose_nothing():
    assert race.run("threads", 4, 25)["lost"] == 0
    assert race.run("processes", 4, 25)["lost"] == 0


def test_unlocked_writers_lose_writes():
    # The sabotage run: if this ever loses nothing, the race test is blind.
    assert race.run("threads", 8, 50, unsafe=True)["lost"] > 0
