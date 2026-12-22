import sample


def test_add_sums_its_arguments() -> None:
    assert sample.add(2, 3) == 5


def test_a_limit_can_be_set() -> None:
    sample.set_limit(10)


def test_the_limit_is_the_one_set_by_the_earlier_test() -> None:
    assert sample.is_at_limit(10) is True
    assert sample.is_at_limit(5) is False
