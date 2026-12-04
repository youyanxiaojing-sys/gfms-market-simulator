import pytest

from gfms.core.digest import CanonicalEncodingError, DigestChain, encode_canonical, state_digest


def test_dictionary_order_does_not_affect_digest() -> None:
    left = {"b": 2, "a": {"y": [1, 2], "x": "文字"}}
    right = {"a": {"x": "文字", "y": [1, 2]}, "b": 2}
    assert encode_canonical(left) == encode_canonical(right)
    assert state_digest(left) == state_digest(right)


def test_float_is_refused_in_persistent_state() -> None:
    with pytest.raises(CanonicalEncodingError):
        encode_canonical({"price": 10.5})


def test_float_refusal_is_deep() -> None:
    with pytest.raises(CanonicalEncodingError):
        encode_canonical({"list": [{"deep": 1.0}]})


def test_set_encoding_is_order_independent() -> None:
    assert encode_canonical({"s": {"b", "a"}}) == encode_canonical({"s": {"a", "b"}})


def test_digest_chain_is_monotonic_and_linked() -> None:
    chain = DigestChain()
    first = chain.append(0, "a" * 64)
    second = chain.append(1, "b" * 64)
    assert first != second
    assert chain.head == second
    with pytest.raises(Exception):
        chain.append(1, "c" * 64)


def test_digest_chain_matches_comparison() -> None:
    chain = DigestChain()
    chain.append(0, "a" * 64)
    chain.append(1, "b" * 64)
    assert chain.matches(["a" * 64, "b" * 64])
    assert not chain.matches(["a" * 64])
