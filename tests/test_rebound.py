"""시장 필터 + 반등 확인 — 200일선 아래여도 지수가 20일선 위면 매수 허용."""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from trader import backtest, setver, strategy  # noqa: E402
import test_bot as tb  # noqa: E402
from test_regime import _bench  # noqa: E402


def _crash_then_bounce():
    """250일 오르다 급락(200일선 아래로) → 마지막 10일 반등(20일선 위, 200일선은 아직 아래)."""
    up = [100 + i * 0.4 for i in range(250)]
    down = [up[-1] * (1 - 0.012 * i) for i in range(1, 41)]
    bounce = [down[-1] * (1 + 0.012 * i) for i in range(1, 11)]
    return up + down + bounce


def test_regime_from_bars_rebound():
    bars = _bench(_crash_then_bounce())
    ok, why = strategy.regime_from_bars(bars)
    assert ok is False and "< 200일선" in why
    ok, why = strategy.regime_from_bars(bars, rebound=True)
    assert ok is True and "반등 확인으로 매수 허용" in why
    falling = _bench(_crash_then_bounce()[:290])                            # 아직 떨어지는 중
    ok, why = strategy.regime_from_bars(falling, rebound=True)
    assert ok is False and "반등 확인 전" in why


def test_regime_map_rebound():
    bars = _bench(_crash_then_bounce())
    last = bars[-1]["date"]
    assert backtest._regime_map(bars)[last] is False
    assert backtest._regime_map(bars, rebound=True)[last] is True
    assert backtest._regime_map(bars, rebound=True)[bars[285]["date"]] is False


def test_settings_and_filter_mode():
    cfg = SimpleNamespace(market="kr", strategy={"market_filter": True, "kr": {"rebound": True}})
    sg = strategy.settings(cfg)
    assert sg["rebound"] and strategy.filter_mode(sg) == "rebound"
    sg = strategy.settings(SimpleNamespace(market="kr", strategy={"rebound": True}))     # 필터 끄면 반등도 무의미
    assert not sg["rebound"] and strategy.filter_mode(sg) is False
    assert strategy.filter_mode(strategy.settings(SimpleNamespace(market="kr", strategy={"market_filter": True}))) is True


def test_grid_and_version_label():
    assert backtest.SHORT_GRID["market_filter"] == [False, True, "rebound"]
    assert backtest.grid_size(backtest.SHORT_GRID) == 1152
    cfg = tb.make_cfg(Path(tempfile.mkdtemp()))
    cfg.strategy = {"market_filter": True, "rebound": True}
    assert "시장 필터 + 반등 확인" in setver.label(setver.fingerprint(cfg))


def test_bot_buys_when_rebound_confirmed():
    _, br, _, bot = tb.setup(decisions=[
        {"code": "000001", "action": "BUY", "amount_krw": 40_000, "confidence": 0.9, "reason": "r"}],
        strategy={"market_filter": True, "rebound": True})
    orig = strategy.regime
    strategy.regime = lambda broker, cfg: strategy.regime_from_bars(_bench(_crash_then_bounce()),
                                                                     rebound=strategy.settings(cfg)["rebound"])
    try:
        out = bot.run(force=True)
    finally:
        strategy.regime = orig
    assert "반등 확인으로 매수 허용" in out and any(o[0] == "BUY" for o in br.orders)


def test_web_save_and_apply():
    import tomllib
    os.environ.update(TRADER_DATA_DIR=tempfile.mkdtemp(), WEB_PASSWORD="secret-pass")
    import web.app as W
    p = Path(tempfile.mkdtemp()) / "config.toml"
    shutil.copy(Path(__file__).resolve().parent.parent / "config.example.toml", p)
    old = W.CONFIG_PATH
    W.CONFIG_PATH = p
    try:
        cl = W.app.test_client()
        with cl.session_transaction() as s:
            s["ok"] = True
        assert "kr_rebound" in cl.get("/settings").get_data(as_text=True)
        base = {"stop": "-5", "take": "10", "min_hold": "1", "core_pct": "0", "signal": "dip", "max_hold": "0",
                "market": "kr"}
        cl.post("/strategy/apply", data={**base, "market_filter": "rebound"})
        t = tomllib.loads(p.read_text())["strategy"]["kr"]
        assert t["market_filter"] is True and t["rebound"] is True
        cl.post("/strategy/apply", data={**base, "market_filter": "1"})
        t = tomllib.loads(p.read_text())["strategy"]["kr"]
        assert t["market_filter"] is True and t["rebound"] is False
        assert "반등 확인" in cl.get("/backtest").get_data(as_text=True)
    finally:
        W.CONFIG_PATH = old


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
