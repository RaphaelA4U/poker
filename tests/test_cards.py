from poker_app.cards import describe, evaluate, hand_name


def ev(text):
    return evaluate(text.split())


def test_category_order():
    hands = [
        "2s 5d 9h Jc Kd 3c 7h",     # high card
        "2s 2d 9h Jc Kd 3c 7h",     # pair
        "2s 2d 9h 9c Kd 3c 7h",     # two pair
        "2s 2d 2h Jc Kd 3c 7h",     # trips
        "2s 3d 4h 5c 6d Kc Kh",     # straight
        "2s 5s 9s Js Ks 3c 7h",     # flush
        "2s 2d 2h Jc Jd 3c 7h",     # full house
        "2s 2d 2h 2c Kd 3c 7h",     # quads
        "5s 6s 7s 8s 9s Kc Kh",     # straight flush
    ]
    scores = [ev(h) for h in hands]
    assert scores == sorted(scores)
    assert [s[0] for s in scores] == list(range(9))


def test_wheel_is_the_lowest_straight():
    wheel = ev("As 2d 3h 4c 5d 9c Kh")
    six_high = ev("2d 3h 4c 5d 6s 9c Kh")
    assert wheel == (4, 5)
    assert six_high > wheel


def test_kickers_decide():
    assert ev("As Kd 7h 4c 2d 9c Ah") > ev("As Qd 7h 4c 2d 9c Ah")
    assert ev("As Kd 7h 7c 2d 9c Ah") == ev("Ac Kh 7h 7c 2d 9c Ad")


def test_two_trips_make_a_full_house():
    assert ev("9s 9d 9h 4c 4d 4h Ks") == (6, 9, 4)


def test_three_pairs_use_the_best_kicker():
    assert ev("As Ad Kh Kc Qd Qh 2s") == (2, 14, 13, 12)


def test_flush_beats_straight_in_the_same_cards():
    assert ev("2s 3s 4s 5s 9s 6d 7h")[0] == 5


def test_names():
    assert hand_name(ev("As Ks Qs Js Ts 2d 3h")) == "a royal flush"
    assert hand_name(ev("6s 6d 6h Jc Jd 3c 7h")) == "a full house, sixes full of jacks"
    assert describe(["As", "Ad"], []) == "pocket aces"
    assert describe(["As", "Kd"], []) == "ace-king offsuit"
    assert describe(["As", "Kd"], ["Ah", "7c", "2d"]) == "a pair of aces"
