"""つまずいたターンの計算し直し（GT-54。設計書 12 確かめ方「つまずいたターンの守り」）。

1 ターンの計算が例外で止まったら、途中まで動いた世界を捨て、つまずいた所を初めから外して、ターンの前
の世界から計算し直す。外し方（手）は、つまずいた所ごとに軽い順に並べる。同じ所でまた落ちたら次の手に
替え、別の所で落ちたら、その手は残して、新しい所の手を試す。

サーバーのターン更新だけが使う（GT-56）。計算の側は時計も DB も知らないので、世界の作り直し・あと
何回計算できるか・通った世界を保存できるかは、呼ぶ側が関数で渡す。
"""

from __future__ import annotations

import gc
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from hakoniwa_core.registry import IslandStage, Stage, WorldStage
from hakoniwa_core.state import WorldState
from hakoniwa_core.turn.engine import Engine, TurnReport
from hakoniwa_core.turn.relief import NONE, TRADE, Fault, Relief, Step, Stumbled

LAST = 2  # 残りがこの回数になって、手が残りの回数より多ければ、大きい手へ飛ぶ（_biggest）
RESTS = ("no_trade", "resting")  # 国を休ませる手（休ませる国の数の限りがある）
PER_ISLAND = ("order", "orders", *RESTS)  # 国ごとの手
MANY = "many"  # 帳簿の確かめで、限りより多くの国が一度に落ちた。国ごとではなく、1 つの所として扱う


class GaveUp(Exception):
    """手が尽きた。どの計算も通らなかったので、ターンは進めない。"""

    def __init__(self, faults: list[Fault], tries: int):
        last = faults[-1]
        who = "" if last.island is None else f"、国 {last.island}"
        super().__init__(
            f"{tries} 回計算しても通りませんでした（最後のつまずき: 段 {last.stage}{who}、"
            f"{last.error}: {last.text}、{last.where}）"
        )
        self.faults = faults
        self.tries = tries


@dataclass
class Outcome:
    """通った計算。relief が空でなければ、守りが動いた。"""

    world: WorldState
    report: TurnReport
    relief: Relief = NONE  # 外した所
    faults: list[Fault] = field(default_factory=list)  # つまずきを、起きた順に
    tries: int = 1


def run(
    engine: Engine,
    make: Callable[[], WorldState],
    tries_left: Callable[[], int],
    unsavable: Callable[[WorldState], Sequence[Fault]] = lambda world: (),
    on_fault: Callable[[Fault, Relief], None] = lambda fault, relief: None,
) -> Outcome:
    """世界を1ターン進める。つまずいたら、そこを外して計算し直す。通らなければ GaveUp。

    make: ターンの前の世界を作る（呼ぶたびに新しい世界を返す）。
    tries_left: あと何回計算できるか（1 回落ちるたびに聞く）。
    unsavable: 通った世界のうち、保存できない所（なければ空）。帳簿の確かめで落ちたのと同じに扱う。
    on_fault: つまずくたびに、そのときに外していた所と一緒に知らせる。
    """
    plan = _Plan(engine)
    relief: Relief | None = NONE
    faults: list[Fault] = []
    tries = 0
    while relief is not None:
        world = make()
        turn = world.turn + 1
        tries += 1
        report = None
        found: Sequence[Fault]
        try:
            report = engine.run_turn(world, relief)
        except Stumbled as e:
            found = e.faults
        else:
            found = unsavable(world)
        if report is not None and not found:
            return Outcome(world, report, relief, faults, tries)
        faults += found
        for fault in found:
            on_fault(fault, relief)
        left = tries_left()
        relief = plan.next(found, _Tried(world, turn, relief, left)) if left > 0 else None
        # 途中まで動いた世界は、次の世界を作る前に手放す（大きい世界を 2 つ持たない）
        del world
        gc.collect()
    raise GaveUp(faults, tries)


class _Tried(NamedTuple):
    """落ちた計算 1 つ。"""

    world: WorldState  # 落ちた所まで（保存できない値で止めたときは、最後まで）動いた世界
    turn: int  # 計算していたターン
    relief: Relief  # そのときに外していた所
    left: int  # あと何回計算できるか


@dataclass
class _Place:
    """つまずいた所 1 つ（国ごとの段では国ごと、世界の段では段ごと）と、その手。"""

    spot: Any  # 同じ所でまた落ちたかを見分ける印（段・例外の種類・行・扱っていた国）
    steps: list[Step]  # まだ試していない手（軽い順）
    now: Step | None = None  # 今の手


class _Plan:
    """つまずきを受け取り、次の計算で外す所を決める。"""

    def __init__(self, engine: Engine):
        self.stages: dict[str, Stage] = engine.registry.stages
        self.most: int = engine.config.get("turn.relief.max_islands")
        # お金か荷を動かす世界の段。確かめが合わなければ、最後にこれを全部閉じる
        self.moves = frozenset(
            s.name for s in engine.stages if isinstance(s, WorldStage) and s.moves
        )
        self.checks = frozenset(s.name for s in engine.stages if s.checks)
        self.places: dict[tuple[str, int | str | None], _Place] = {}
        self.settled: list[tuple[str, Step]] = []  # つまずきを越えた手（つまずいた段, 手）
        # 世界の段の行ごとに、つまずいた国と、効かなかった手の種類
        self.seen: dict[Any, set[int | None]] = {}
        self.useless: dict[Any, set[Any]] = {}

    def next(self, faults: Sequence[Fault], tried: _Tried) -> Relief | None:
        """落ちた所ごとに、手を 1 つ進める。次に外す所を返す（尽きたら None）。"""
        stage = faults[0].stage
        who = [f.island for f in faults if f.island is not None]
        if stage in self.checks and len(who) > self.most:
            # 帳簿の確かめで一度に多くの国が落ちた: 国ではなく、世界の段のほうがおかしいとみる。1 国
            # ずつの手は、効いた分（今は落ちていない国の分）だけを残す
            for key in [k for k in self.places if k[0] == stage and k[1] != MANY]:
                place = self.places.pop(key)
                if key[1] not in who and place.now is not None:
                    self.settled.append((stage, place.now))
            ok = self._advance((stage, MANY), who, faults[0], tried)
        else:
            ok = all(self._advance((f.stage, f.island), f.suspects, f, tried) for f in faults)
        return self._total() if ok else None

    def _advance(
        self,
        key: tuple[str, int | str | None],
        who: Sequence[int],
        fault: Fault,
        tried: _Tried,
    ) -> bool:
        """つまずいた所 1 つの手を進める。試せる手がなければ False。"""
        whole = fault.island is None  # 世界の段
        line = (fault.stage, fault.error, fault.where)
        spot = MANY if key[1] == MANY else (*line, who[0] if who else None)
        place = self.places.get(key)
        if place is not None and place.spot == spot:  # 同じ所でまた落ちた: 今の手は効いていない
            if whole and place.now is not None:
                self.useless.setdefault(line, set()).add(_kind(place.now))
        else:
            if place is not None and place.now is not None:
                self.settled.append((key[0], place.now))
                if whole:  # 越えられた手は、同じ行で次に落ちた国にも試す
                    self.useless.get(place.spot[:-1], set()).discard(_kind(place.now))
            place = self.places[key] = _Place(spot, self._steps(key, who, fault))
            if whole:
                # 同じ行でほかの国もつまずいたら、もう効かなかった手は飛ばす。限りより多くの国が
                # つまずいたら、国ごとの手をやめる
                seen = self.seen.setdefault(line, set())
                seen.add(spot[-1])
                skip = self.useless.get(line, set())
                place.steps = [
                    s
                    for s in place.steps
                    if _kind(s) not in skip and not (len(seen) > self.most and s.kind in PER_ISLAND)
                ]
        place.now = None
        base = self._total()
        steps = [s for s in place.steps if self._useful(s, base, fault, tried)]
        if not steps:
            return False
        jump = tried.left <= LAST and len(steps) > tried.left
        place.now = _biggest(steps) if jump else steps[0]
        place.steps = place.steps[place.steps.index(place.now) + 1 :]
        if place.now.kind not in PER_ISLAND:
            self._drop_covered(key, place.now)
        return True

    def _steps(
        self, key: tuple[str, int | str | None], who: Sequence[int], fault: Fault
    ) -> list[Step]:
        """このつまずきに試す手を、軽い順に並べる（設計書 12 の表）。"""
        stage = self.stages[fault.stage]
        steps: list[Step] = []
        if key[1] == MANY:
            steps.append(Step("orders", frozenset(who)))
        else:
            if fault.order is not None:
                steps.append(Step("order", frozenset({fault.order})))
            steps += [Step("orders", frozenset({i})) for i in who]
            if isinstance(stage, IslandStage):
                if stage.checks:  # 帳簿を崩したのが貿易の段なら、貿易だけを休ませれば足りる
                    steps.append(Step("no_trade", frozenset(who)))
                steps.append(Step("resting", frozenset(who)))
            else:
                steps.append(Step("handed", frozenset({stage.name})))
                if stage.name == TRADE:
                    steps += [Step("no_trade", frozenset({i})) for i in who]
                # 確かめの段は閉じない（GT-55）
                steps.append(Step("closed", frozenset({TRADE if stage.checks else stage.name})))
        if stage.checks:
            steps.append(Step("closed", self.moves))
        return steps

    def _useful(self, step: Step, base: Relief, fault: Fault, tried: _Tried) -> bool:
        """試す値打ちのある手か。base はほかの所の手だけを合わせた物。一緒に落ちたほかの国が同じ手
        （世界の段を全部閉じる）を先に選んでいても、落ちた計算で使っていなければ、試す値打ちがある。"""
        if step.kind == "orders" and not any(  # 落ちた計算で、まだ失敗にしていない命令が動いた国か
            o.executed_turn == tried.turn and not tried.relief.fails(i, o.id)
            for i in step.what
            for o in tried.world.islands[i].orders
        ):
            return False
        if step.kind == "handed" and not fault.queued:  # 渡された命令が残っていない
            return False
        if step.kind in RESTS and len(base.outside | step.what) > self.most:
            return False
        return not tried.relief.has(step)

    def _drop_covered(self, key: tuple[str, int | str | None], step: Step) -> None:
        """段ごとの手（渡された命令を全部失敗・段を閉じる）を選んだら、その段のつまずきのために足して
        いた手は外す（渡された命令を失敗にするだけなら、国の貿易を休ませた手は残す）。確かめの段の
        ために足した手は残す: 国の中で崩れた帳簿は、世界の段を閉じても直らない。"""
        self.settled = [
            (s, done)
            for s, done in self.settled
            if s not in step.what or (step.kind == "handed" and done.kind == "no_trade")
        ]
        for other in [k for k in self.places if k != key and k[0] in step.what]:
            del self.places[other]

    def _total(self) -> Relief:
        relief = NONE
        for step in [*(s for _, s in self.settled), *(p.now for p in self.places.values())]:
            if step is not None:
                relief = relief.add(step)
        return relief


def _biggest(steps: Sequence[Step]) -> Step:
    """残りの回数が少ないときに飛ぶ、大きい手。ふつうは一番下の手だが、国をひと月休ませる手があれば、
    それを先にする: 帳簿の確かめで落ちた国では、下の手（世界の段を全部閉じる）を使っても、その国の
    中で崩れた帳簿は直らない。世界の段を閉じる手は、まだ回数があれば、その次に試す。"""
    return next((s for s in steps if s.kind == "resting"), steps[-1])


def _kind(step: Step) -> Any:
    """手の種類。国ごとの手は、どの国でも同じ種類とみる。"""
    return step.kind if step.kind in PER_ISLAND else step
