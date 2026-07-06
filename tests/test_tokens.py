"""
Behavioral tests for Token, Marking, ArcIndex, CallableMap, ArcDef.is_satisfied, and Node.__abs__.
"""

from __future__ import annotations

# Python imports
from dataclasses import dataclass

# Pip imports
import pytest

# Internal imports
from petrus.dsl import Net
from petrus.schema import ArcDef
from petrus.tokens import ArcIndex, CallableMap, Marking, Token
from petrus.types import ArcKind, NetPath


# Module-level dataclasses for CallableMap tests (get_type_hints needs module globals)
@dataclass(frozen=True)
class _Msg:
    text: str


@dataclass(frozen=True)
class _Item:
    val: int


# ── Token ────────────────────────────────────────────────────


class TestToken:
    def test_empty_token_is_black_token(self):
        t = Token()
        assert len(t) == 0
        assert bool(t) is True  # exists = True, even empty

    def test_single_payload(self):
        t = Token("hello")
        assert t.get(str) == "hello"
        assert t.get(int) is None

    def test_multiple_payloads(self):
        t = Token("hello", 42)
        assert t.get(str) == "hello"
        assert t.get(int) == 42

    def test_duplicate_types_rejected(self):
        with pytest.raises(AssertionError, match="duplicate types"):
            Token("a", "b")

    def test_get_with_dataclass(self):
        @dataclass(frozen=True)
        class Msg:
            text: str

        t = Token(Msg("hi"))
        assert t.get(Msg).text == "hi"

    def test_merge_combines_payloads(self):
        t1 = Token("hello")
        t2 = Token(42)
        merged = Token.merge(t1, t2)
        assert merged.get(str) == "hello"
        assert merged.get(int) == 42

    def test_merge_empty_tokens(self):
        merged = Token.merge(Token(), Token())
        assert len(merged) == 0

    def test_iter_yields_payloads(self):
        t = Token("a", 1)
        values = set(t)
        assert values == {"a", 1}

    def test_eq_same_payloads(self):
        assert Token("a", 1) == Token("a", 1)

    def test_eq_different_payloads(self):
        assert Token("a") != Token("b")
        assert Token("a") != Token(1)

    def test_eq_not_token(self):
        assert Token() != "not a token"

    def test_repr_empty(self):
        assert repr(Token()) == "Token()"

    def test_repr_with_payloads(self):
        r = repr(Token("hello"))
        assert "Token(" in r and "hello" in r


# ── Marking ──────────────────────────────────────────────────


class TestMarking:
    def test_from_counts_creates_black_tokens(self):
        m = Marking.from_counts({NetPath("net", "p1"): 2})
        queue = m[NetPath("net", "p1")]
        assert len(queue) == 2
        assert all(isinstance(t, Token) for t in queue)
        assert all(len(t) == 0 for t in queue)  # black tokens

    def test_from_counts_skips_zero(self):
        m = Marking.from_counts(
            {
                NetPath("net", "p1"): 0,
                NetPath("net", "p2"): 1,
            }
        )
        # Zero-count creates empty tuple, counts() filters it
        assert m.token_counts() == {NetPath("net", "p2"): 1}

    def test_get_missing_returns_empty_tuple(self):
        m = Marking()
        assert m.get(NetPath("net", "missing")) == ()

    def test_copy_is_independent(self):
        m = Marking.from_counts({NetPath("net", "p1"): 1})
        m2 = m.copy()
        m2.consume(
            NetPath("net", "p1"),
            1,
        )
        # Original unchanged
        assert len(m.get(NetPath("net", "p1"))) == 1
        assert len(m2.get(NetPath("net", "p1"))) == 0

    def test_counts_returns_non_zero(self):
        m = Marking()
        p1 = NetPath("net", "p1")
        m[p1] = (Token(), Token())
        assert m.token_counts() == {p1: 2}

    def test_consume_removes_from_front(self):
        p = NetPath("net", "p")
        t1, t2 = Token("first"), Token("second")
        m = Marking({p: (t1, t2)})
        consumed = m.consume(p, 1)
        assert consumed == [t1]
        assert m[p] == (t2,)

    def test_consume_all_removes_key(self):
        p = NetPath("net", "p")
        m = Marking({p: (Token(),)})
        m.consume(p, 1)
        assert p not in m

    def test_consume_empty_place(self):
        p = NetPath("net", "p")
        m = Marking()
        consumed = m.consume(p, 1)
        assert consumed == []

    def test_deposit_appends_to_queue(self):
        p = NetPath("net", "p")
        m = Marking({p: (Token("a"),)})
        m.deposit(p, Token("b"))
        assert len(m[p]) == 2
        assert m[p][0].get(str) == "a"
        assert m[p][1].get(str) == "b"

    def test_deposit_to_empty_place(self):
        p = NetPath("net", "p")
        m = Marking()
        m.deposit(p, Token("x"))
        assert len(m[p]) == 1

    def test_peek_does_not_consume(self):
        p = NetPath("net", "p")
        m = Marking({p: (Token("a"), Token("b"))})
        peeked = m.peek(p, 1)
        assert len(peeked) == 1
        assert len(m[p]) == 2  # unchanged

    def test_peek_empty_place(self):
        m = Marking()
        assert (
            m.peek(
                NetPath("net", "p"),
                1,
            )
            == []
        )

    def test_peek_weight_greater_than_available(self):
        p = NetPath("net", "p")
        m = Marking({p: (Token(),)})
        peeked = m.peek(p, 5)
        assert len(peeked) == 1  # returns what's available


# ── ArcIndex ─────────────────────────────────────────────────


class TestArcIndex:
    def test_get_missing_returns_empty_list(self):
        idx = ArcIndex()
        assert idx.get(NetPath("net", "t")) == []

    def test_all_satisfied_normal_arc(self):
        p, t = NetPath("net", "p"), NetPath("net", "t")
        arc = ArcDef(source="p", target="t", weight=1, kind=ArcKind.NORMAL)
        idx = ArcIndex({t: [(p, arc)]})
        marking = Marking({p: (Token(),)})
        assert idx.all_satisfied(t, marking) is True

    def test_all_satisfied_insufficient_tokens(self):
        p, t = NetPath("net", "p"), NetPath("net", "t")
        arc = ArcDef(source="p", target="t", weight=2, kind=ArcKind.NORMAL)
        idx = ArcIndex({t: [(p, arc)]})
        marking = Marking({p: (Token(),)})  # only 1, need 2
        assert idx.all_satisfied(t, marking) is False

    def test_all_satisfied_inhibitor_blocks(self):
        p, t = NetPath("net", "p"), NetPath("net", "t")
        arc = ArcDef(source="p", target="t", weight=1, kind=ArcKind.INHIBITOR)
        idx = ArcIndex({t: [(p, arc)]})
        marking = Marking({p: (Token(),)})  # has token -> inhibitor blocks
        assert idx.all_satisfied(t, marking) is False

    def test_all_satisfied_inhibitor_allows_when_empty(self):
        p, t = NetPath("net", "p"), NetPath("net", "t")
        arc = ArcDef(source="p", target="t", weight=1, kind=ArcKind.INHIBITOR)
        idx = ArcIndex({t: [(p, arc)]})
        marking = Marking()  # empty -> inhibitor allows
        assert idx.all_satisfied(t, marking) is True

    def test_consume_normal_arc(self):
        p, t = NetPath("net", "p"), NetPath("net", "t")
        arc = ArcDef(source="p", target="t", weight=1, kind=ArcKind.NORMAL)
        idx = ArcIndex({t: [(p, arc)]})
        marking = Marking({p: (Token("data"),)})
        consumed = idx.consume(t, marking)
        assert len(consumed) == 1
        assert consumed[0].get(str) == "data"
        assert p not in marking  # consumed

    def test_consume_read_arc_preserves(self):
        p, t = NetPath("net", "p"), NetPath("net", "t")
        arc = ArcDef(source="p", target="t", weight=1, kind=ArcKind.READ)
        idx = ArcIndex({t: [(p, arc)]})
        marking = Marking({p: (Token("data"),)})
        consumed = idx.consume(t, marking)
        assert len(consumed) == 1
        assert len(marking[p]) == 1  # still there

    def test_peek_tokens_normal_and_read(self):
        p1, p2, t = (
            NetPath("n", "p1"),
            NetPath("n", "p2"),
            NetPath("n", "t"),
        )
        idx = ArcIndex(
            {
                t: [
                    (p1, ArcDef(source="p1", target="t", weight=1, kind=ArcKind.NORMAL)),
                    (p2, ArcDef(source="p2", target="t", weight=1, kind=ArcKind.READ)),
                ]
            }
        )
        marking = Marking({p1: (Token("a"),), p2: (Token("b"),)})
        peeked = idx.peek_tokens(t, marking)
        assert len(peeked) == 2  # both normal and read

    def test_peek_tokens_skips_inhibitor(self):
        p, t = NetPath("n", "p"), NetPath("n", "t")
        idx = ArcIndex({t: [(p, ArcDef(source="p", target="t", weight=1, kind=ArcKind.INHIBITOR))]})
        marking = Marking()
        peeked = idx.peek_tokens(t, marking)
        assert peeked == []  # inhibitor not peeked

    def test_deposit(self):
        p, t = NetPath("n", "p"), NetPath("n", "t")
        idx = ArcIndex({t: [(p, ArcDef(source="p", target="t", weight=1, kind=ArcKind.NORMAL))]})
        marking = Marking()
        idx.deposit(t, marking, Token("out"))
        assert len(marking[p]) == 1
        assert marking[p][0].get(str) == "out"

    def test_no_transition_returns_empty(self):
        idx = ArcIndex()
        marking = Marking()
        assert (
            idx.all_satisfied(
                NetPath("n", "t"),
                marking,
            )
            is True
        )
        assert (
            idx.consume(
                NetPath("n", "t"),
                marking,
            )
            == []
        )
        assert (
            idx.peek_tokens(
                NetPath("n", "t"),
                marking,
            )
            == []
        )


# ── CallableMap ──────────────────────────────────────────────


class TestCallableMap:
    def test_resolve_extracts_typed_arg(self):
        def my_guard(msg: _Msg) -> bool:
            return msg.text == "ok"

        cm = CallableMap({"check": my_guard})
        fn, kwargs = cm.resolve("check", [Token(_Msg("ok"))])
        assert fn(**kwargs) is True

    def test_resolve_no_matching_type(self):
        def my_guard(msg: str) -> bool:
            return msg == "ok"

        cm = CallableMap({"check": my_guard})
        with pytest.raises(TypeError, match="resolve.*check.*msg.*expects.*str"):
            cm.resolve("check", [Token(42)])  # int, not str

    def test_resolve_list_annotation(self):
        def my_handler(items: list[_Item]) -> str:
            return ",".join(str(i.val) for i in items)

        cm = CallableMap({"process": my_handler})
        fn, kwargs = cm.resolve("process", [Token(_Item(1)), Token(_Item(2))])
        assert fn(**kwargs) == "1,2"

    def test_empty_callable_map(self):
        cm = CallableMap()
        assert len(cm) == 0

    def test_contains_registered_name(self):
        cm = CallableMap({"foo": lambda: None})
        assert "foo" in cm
        assert "bar" not in cm


# ── ArcDef.is_satisfied ─────────────────────────────────────


class TestArcDefIsSatisfied:
    def test_normal_satisfied(self):
        arc = ArcDef(source="p", target="t", weight=2, kind=ArcKind.NORMAL)
        assert arc.is_satisfied(2) is True
        assert arc.is_satisfied(3) is True

    def test_normal_not_satisfied(self):
        arc = ArcDef(source="p", target="t", weight=2, kind=ArcKind.NORMAL)
        assert arc.is_satisfied(1) is False
        assert arc.is_satisfied(0) is False

    def test_read_same_as_normal(self):
        arc = ArcDef(source="p", target="t", weight=1, kind=ArcKind.READ)
        assert arc.is_satisfied(1) is True
        assert arc.is_satisfied(0) is False

    def test_inhibitor_satisfied_when_below_weight(self):
        arc = ArcDef(source="p", target="t", weight=1, kind=ArcKind.INHIBITOR)
        assert arc.is_satisfied(0) is True

    def test_inhibitor_not_satisfied_when_at_or_above(self):
        arc = ArcDef(source="p", target="t", weight=1, kind=ArcKind.INHIBITOR)
        assert arc.is_satisfied(1) is False
        assert arc.is_satisfied(5) is False


# ── Node.__abs__ ──────────────────────────────────────────


class TestNodeAbs:
    def test_abs_returns_absolute_path(self):
        net = Net("root")
        net.p.start(initial=1) > net.t.go > net.p.end
        assert abs(net.p.start) == NetPath("root", "start")
        assert abs(net.t.go) == NetPath("root", "go")

    def test_abs_with_subnets(self):
        root = Net("root")
        sub = root.s.sub
        sub.p.inner(initial=1) > sub.t.step > sub.p.out
        assert abs(sub.p.inner) == NetPath("root", "sub", "inner")
