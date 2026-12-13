import pytest
import sample

_attempts_seen: list[bool] = []


def test_is_adult() -> None:
    assert sample.is_adult(18) is True
    assert sample.is_adult(17) is False


def test_both() -> None:
    assert sample.both(True, False) is False
    assert sample.both(True, True) is True


def test_total() -> None:
    assert sample.total(3, 4) == 12


def test_is_smaller_only_runs_it() -> None:
    assert sample.is_smaller(1, 2)


def test_count_down() -> None:
    assert sample.count_down(3) == 0


@pytest.mark.parametrize('level', sample.LEVELS)
def test_double(level: int) -> None:
    assert sample.double(level) == 4


def test_is_retry_safe_fails_its_first_attempt() -> None:
    _attempts_seen.append(sample.is_retry_safe(1))
    assert len(_attempts_seen) > 1
