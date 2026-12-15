"""웹 화면 — 백테스트 · 전략."""

from flask import flash, redirect, render_template, request, url_for

from trader import config as cfgmod  # noqa: E402
from trader.journal import Journal  # noqa: E402
from web import settings_io  # noqa: E402
from web import app as webapp  # noqa: E402,F401
from web.app import app, login_required  # noqa: E402,F401


# ── 백테스트 ───────────────────────────────────────────────
from trader.strategy import BENCH  # noqa: E402


def _run_backtest(market: str, p: dict) -> None:
    from trader import backtest
    from trader.runner import make_broker, market_cfg
    c = market_cfg(webapp.cfg(), market)
    j = Journal(c.db_path)
    prog = lambda k, n, code: webapp._job.update(progress=f"{k}/{n} {code}")  # noqa: E731
    try:
        if p.get("replay"):
            from trader import replay
            r = replay.run(c, make_broker(c), progress=prog)
            j.add_log(c.ledger, "backtest", "web",
                      f"재현 점검 {r['start']}~: 일치율 {r['match_rate']}% · 백테스트 {r['bt_return_pct']:+.2f}% vs "
                      f"그림자 {r['shadow_pct'] if r['shadow_pct'] is not None else 0:+.2f}% — {r['verdict']}")
            return
        if p.get("sweep"):
            from trader.signals import label
            r = backtest.sweep(c, make_broker(c), p["days"], p["symbols"], BENCH[market][0], progress=prog,
                               kind=p.get("kind", "full"))
            best = r["rows"][r["pick"]] if r.get("pick") is not None else None
            j.add_log(c.ledger, "backtest", "web", f"{'단기 매매' if r['kind'] == 'short' else '자동'} 비교 "
                      f"{len(r['rows'])}개 조합 ({r['seconds']}초)" + (
                f" — 추천: {label(best['signal'])} · 손절 {(str(best['stop_atr']) + '×ATR') if best.get('stop_atr') else str(best['stop']) + '%'} · 익절 +{best['take']}% · "
                f"보유 {best['min_hold']}~{best['max_hold'] or '∞'}일 · "
                f"시장필터 {'켬+반등' if best['market_filter'] == 'rebound' else ('켬' if best['market_filter'] else '끔')} · 코어 {best['core_pct']}% → 수익률 "
                f"{best['return_pct']:+.2f}% (낙폭 {best['mdd_pct']}%)"
                + (f", 뒤 기간 {best['oos_return_pct']:+.2f}%" if "oos_return_pct" in best else "") if best else "")
                + (f"\n앞/뒤 기간 검증: 상위 {r['validation']['top']}개 중 뒤 기간 플러스 "
                   f"{r['validation']['oos_positive']}개" if r.get("validation") else ""))
            return
        res = backtest.run_job(c, make_broker(c), p["days"], p["stop"], p["take"], p["symbols"], BENCH[market][0],
                               progress=prog, min_hold=p.get("min_hold"), market_filter=p.get("market_filter"),
                               core_pct=p.get("core_pct"), signal_mode=p.get("signal"), max_hold=p.get("max_hold"),
                               guard=p.get("guard"), stop_atr=p.get("stop_atr"))
        j.add_log(c.ledger, "backtest", "web",
                  f"백테스트 {res.get('start')}~{res.get('end')}: 수익률 {res['return_pct']:+.2f}% "
                  f"(기준 {res.get('bench_pct')}%), 최대 낙폭 {res['mdd_pct']}%, 거래 {res['n']}회 ({res['seconds']}초)")
    except Exception as e:  # noqa: BLE001
        j.add_log(c.ledger, "backtest", "web", f"❌ 백테스트 실패: {e}")


def lines_svg(series: list[list[float]], labels: list[str], classes: list[str]) -> str:
    pts_all = [v for s in series for v in s if v is not None]
    if not pts_all or max(len(s) for s in series) < 2:
        return ""
    w, h, pad = 600, 170, 6
    lo, hi = min(pts_all), max(pts_all)
    span = (hi - lo) or 1
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="자산 비교">']
    for s, cl in zip(series, classes):
        n = len(s)
        pts = " ".join(f"{pad + i * (w - 2 * pad) / (n - 1):.1f},{h - pad - (v - lo) * (h - 2 * pad) / span:.1f}"
                       for i, v in enumerate(s) if v is not None)
        out.append(f'<polyline points="{pts}" class="line {cl}"/>')
    out.append("</svg>")
    return "".join(out)


@app.route("/backtest", methods=["GET", "POST"])
@login_required
def backtest_page():
    from trader import backtest
    m = webapp.current_market()
    base = webapp.cfg()
    c = base.for_market(m)
    if request.method == "POST" and request.form.get("mode") == "replay":
        err = webapp._start_job("backtest", m, {"replay": True})
        flash(err or "🔁 재현 점검을 시작했어요 — 그림자 장부 기간을 백테스트로 다시 돌려 비교해요 (1~2분).",
              "err" if err else "ok")
        return redirect(url_for("backtest_page") + "#replay")
    if request.method == "POST":
        f = request.form
        try:
            days = int(f.get("days", "500"))
            stop = float(f.get("stop", c.stop_loss_pct))
            take = float(f.get("take", c.take_profit_pct))
            min_hold = int(f.get("min_hold", c.min_hold_days))
            core_pct = int(float(f.get("core_pct", 0) or 0))
            max_hold = int(float(f.get("max_hold", 0) or 0))
            stop_atr = float(f.get("stop_atr", 0) or 0)
        except ValueError:
            flash("숫자를 확인하세요.", "err")
            return redirect(url_for("backtest_page"))
        from trader.signals import MODES
        signal = f.get("signal", "trend") if f.get("signal") in MODES else "trend"
        if days not in (250, 500, 750, 1250) or not (-50 <= stop < 0) or not (0 < take <= 200) \
                or not (0 <= min_hold <= 60) or not (0 <= core_pct <= 90) or not (0 <= max_hold <= 60) \
                or not (0 <= stop_atr <= 10):
            flash("기간·손절(-50~0)·익절(0~200)·보유일(0~60)·코어(0~90%)를 확인하세요.", "err")
            return redirect(url_for("backtest_page"))
        syms = [cfgmod.norm_symbol(x, m) for x in (f.get("symbols") or "").replace(",", " ").split()]
        syms = list(dict.fromkeys(x for x in syms if x))[:40] or c.symbols[:40]
        kind = {"sweep": "full", "short": "short"}.get(f.get("mode") or "")
        sweep = bool(kind)
        err = webapp._start_job("backtest", m, {"days": days, "stop": stop, "take": take, "symbols": syms, "sweep": sweep,
                                         "kind": kind or "full", "min_hold": min_hold, "signal": signal,
                                         "max_hold": max_hold,
                                         "market_filter": ("rebound" if f.get("rebound") else True) if f.get("market_filter") else False,
                                         "core_pct": core_pct, "guard": bool(f.get("guard")), "stop_atr": stop_atr})
        n = backtest.grid_size(backtest.GRIDS[kind]) if kind else 0
        flash(err or (f"🔍 {'단기 매매' if kind == 'short' else '자동'} 비교를 시작했어요 — {len(syms)}종목 × 조합 {n}개, "
                      f"보통 1~3분 (데이터를 처음 받으면 더)." if sweep else
                      f"🧪 백테스트를 시작했어요 — {len(syms)}종목, 처음엔 데이터 받느라 1~3분 걸려요."),
              "err" if err else "ok")
        return redirect(url_for("backtest_page") + ("#sweep" if sweep else ""))
    r = backtest.load(c.data_dir, m)
    chart = ""
    if r and r.get("curve"):
        eq = [x["equity"] for x in r["curve"]]
        bmap = {x["date"]: x["v"] for x in r.get("bench_curve") or []}
        chart = lines_svg([eq, [bmap.get(x["date"]) for x in r["curve"]]] if bmap else [eq],
                          ["봇 전략", "기준"], ["up" if eq[-1] >= eq[0] else "down", "bench"])
    from trader import strategy
    from trader.signals import MODES
    return render_template("backtest.html", c=c, base=base, market=m, r=r, chart=chart, bench=BENCH[m],
                           busy=webapp._busy(c), job=webapp._job, sw=backtest.load_sweep(c.data_dir, m), sg=strategy.settings(c),
                           modes={k: v[0] for k, v in MODES.items()},
                           n_full=backtest.grid_size(backtest.GRID), n_short=backtest.grid_size(backtest.SHORT_GRID),
                           rp=_replay(c), shadow_on=c.ai_provider != "rules")


def _replay(c):
    from trader import replay
    return replay.load(c.data_dir, c.market)


def _mf(v):
    """폼의 시장 필터 값 → False · True · "rebound"."""
    if v == "rebound":
        return "rebound"
    return v in ("1", "on", "true", "True")


def _market_values(f, p: str) -> tuple[dict | None, str | None]:
    """폼에서 시장별 전략 값 (p = 'kr_' / 'us_'). (값, 오류)"""
    from trader.signals import MODES
    try:
        v = {"signal": f.get(p + "signal", "trend"), "max_hold_days": int(float(f.get(p + "max_hold_days", 0) or 0)),
             "stop_loss_pct": float(f.get(p + "stop")), "take_profit_pct": float(f.get(p + "take")),
             "min_hold_days": int(float(f.get(p + "min_hold", 0) or 0)),
             "market_filter": f.get(p + "market_filter") in ("1", "on", "true", "True"),
             "rebound": f.get(p + "rebound") in ("1", "on", "true", "True"),
             "guard": f.get(p + "guard") in ("1", "on", "true", "True"),
             "late_buy": f.get(p + "late_buy") in ("1", "on", "true", "True"),
             "core_pct": int(float(f.get(p + "core_pct", 0) or 0)),
             "stop_atr": float(f.get(p + "stop_atr", 0) or 0)}
    except (TypeError, ValueError):
        return None, "숫자를 확인하세요."
    if not 0 <= v["stop_atr"] <= 10:
        return None, "ATR 손절 배수는 0~10 입니다."
    if not 0 <= v["core_pct"] <= 90:
        return None, "코어 비중은 0~90% 입니다."
    if v["signal"] not in MODES or not (0 <= v["max_hold_days"] <= 60 and -50 <= v["stop_loss_pct"] < 0
                                        and 0 < v["take_profit_pct"] <= 200 and 0 <= v["min_hold_days"] <= 60):
        return None, "손절(-50~0)·익절(0~200)·최소/최대 보유일(0~60)을 확인하세요."
    return v, None


def _write_market(text: str, mk: str, v: dict) -> str:
    for k, val in v.items():
        text = settings_io._set(text, f"strategy.{mk}", k, val)
    return text


@app.post("/strategy/save")
@login_required
def strategy_save():
    f = request.form
    vals = {}
    for mk in ("kr", "us"):
        if f.get(mk + "_stop") is None:
            continue
        v, err = _market_values(f, mk + "_")
        if err:
            flash(f"{'국내' if mk == 'kr' else '미국'}: {err}", "err")
            return redirect(url_for("settings") + "#strategy")
        vals[mk] = v
    text = webapp.CONFIG_PATH.read_text(encoding="utf-8")
    for mk, v in vals.items():
        text = _write_market(text, mk, v)
    text = settings_io._set(text, "strategy", "rule_sell", "ai" if f.get("rule_sell") == "ai" else "direct")
    for k, hi in (("chase_max_ret5", 100), ("protect_at_pct", 100), ("trail_pct", 50), ("reentry_days", 30)):
        if f.get(k) is None:
            continue
        try:
            num = float(f.get(k) or 0)
        except ValueError:
            num = -1
        if not 0 <= num <= hi:
            flash(f"보호 규칙 값은 0~{hi} 사이로 넣으세요.", "err")
            return redirect(url_for("settings") + "#strategy")
        text = settings_io._set(text, "strategy", k, int(num) if k == "reentry_days" else num)
    for mk in ("kr", "us"):
        v = cfgmod.norm_symbol((f.get(f"core_{mk}") or "").strip(), mk)
        if v:
            text = settings_io._set(text, "strategy", f"core_{mk}", v)
    webapp.CONFIG_PATH.write_text(text, encoding="utf-8")
    flash("전략 설정을 저장했습니다. 다음 실행부터 적용돼요.", "ok")
    return redirect(url_for("settings") + "#strategy")


@app.post("/strategy/apply")
@login_required
def strategy_apply():
    """자동 비교 결과 한 줄(또는 설정 화면)을 실제 설정에 적용."""
    f = request.form
    try:
        stop, take = float(f["stop"]), float(f["take"])
        hold, core = int(f["min_hold"]), int(float(f["core_pct"]))
        max_hold = int(float(f.get("max_hold", 0) or 0))
        stop_atr = float(f.get("stop_atr", 0) or 0)
    except (KeyError, ValueError):
        flash("값이 올바르지 않습니다.", "err")
        return redirect(request.referrer or url_for("settings"))
    from trader.signals import MODES, label
    signal = f.get("signal") or "trend"
    if not (-50 <= stop < 0 and 0 < take <= 200 and 0 <= hold <= 60 and 0 <= core <= 90
            and 0 <= max_hold <= 60 and signal in MODES and 0 <= stop_atr <= 10):
        flash("범위를 벗어난 값입니다.", "err")
        return redirect(request.referrer or url_for("settings"))
    mk = f.get("market") if f.get("market") in ("kr", "us") else webapp.current_market()
    text = webapp.CONFIG_PATH.read_text(encoding="utf-8")
    vals = {"signal": signal, "max_hold_days": max_hold, "stop_loss_pct": stop,
            "take_profit_pct": take, "min_hold_days": hold,
            "market_filter": bool(_mf(f.get("market_filter"))), "rebound": _mf(f.get("market_filter")) == "rebound",
            "core_pct": core, "stop_atr": stop_atr}
    if f.get("guard") in ("0", "1"):                   # 자동 비교 줄의 보호 규칙 끔/켬도 함께 적용
        vals["guard"] = f.get("guard") == "1"
    text = _write_market(text, mk, vals)
    for mk in ("kr", "us"):
        v = (f.get(f"core_{mk}") or "").strip()
        if v:
            v = cfgmod.norm_symbol(v, mk)
            if v:
                text = settings_io._set(text, "strategy", f"core_{mk}", v)
    webapp.CONFIG_PATH.write_text(text, encoding="utf-8")
    stop_txt = f"{stop_atr:g}×ATR" if stop_atr else f"{stop}%"
    c = webapp.cfg()
    Journal(c.db_path).add_log(c.for_market(mk).ledger, "strategy", "web",
                               f"{'국내' if mk == 'kr' else '미국'} 전략 적용: {label(signal)} · 최대 보유 {max_hold or '제한 없음'}{'일' if max_hold else ''} · 손절 {stop_txt} · 익절 +{take}% · 최소 보유 {hold}일 · 시장필터 "
                               f"{({'rebound': '켬+반등 확인'}.get(f.get('market_filter')) or ('켬' if _mf(f.get('market_filter')) else '끔'))} · 코어 {core}%"
                               + (f" · 보호 규칙 {'켬' if vals['guard'] else '끔'}" if "guard" in vals else ""))
    flash(f"적용했어요: {label(signal)} · 최대 보유 {str(max_hold) + '일' if max_hold else '제한 없음'} · 손절 {stop_txt} · 익절 +{take}% · 최소 보유 {hold}일 · 시장 필터 "
          f"{({'rebound': '켬+반등 확인'}.get(f.get('market_filter')) or ('켬' if _mf(f.get('market_filter')) else '끔'))} · 코어 {core}%"
          f"{(' · 보호 규칙 ' + ('켬' if vals['guard'] else '끔')) if 'guard' in vals else ''} — "
          f"{'국내' if mk == 'kr' else '미국'}에 적용, 다음 실행부터", "ok")
    return redirect(request.referrer or url_for("settings"))
