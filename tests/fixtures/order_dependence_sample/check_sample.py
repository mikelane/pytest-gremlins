import sample


def test_add_sums_its_arguments() -> None:
    assert sample.add(2, 3) == 5


# Asserts nothing: it exists only to create the state the next test reads.
def test_it_sets_the_limit_for_the_next_test() -> None:
    sample.set_limit(10)


def test_the_limit_is_the_one_set_by_the_earlier_test() -> None:
    assert sample.is_at_limit(10) is True
    assert sample.is_at_limit(5) is False
