"""NH 미국주식 체결 확인 — 명세 261218 항목 이름 · 밀린 주문 복구 · 연속 실패 알림."""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_markets import us_cfg  # noqa: E402  (nhplug 환경변수도 여기서 설정)
import nhplug  # noqa: E402

from trader import fills  # noqa: E402
from trader.broker import BrokerError, OrderResult  # noqa: E402
from trader.journal import Journal  # noqa: E402
from trader.nh_us import NHUSBroker  # noqa: E402

ROW = {"orr_no": 812, "iem_cd": "KMI", "orr_qty": 1.0, "cns_qty": 1.0, "cns_pr": 33.63, "ny_cns_orr_qty": 0.0,
       "can_qty": 0.0, "ato_orr_sts_cd": "3"}


def server(rows_by_day, seen=None):
    def call(path, body):
        assert path == "/gbstock/inquiry/v1/unexecuted", path
        if "sby_dit_cd" not in body:
            raise RuntimeError("[http] IGW40099 sby_dit_cd(해외증권매매구분코드) 항목을 입력하세요")
        if seen is not None:
            seen.append(body)
        return {"Output_0": rows_by_day.get(body["orr_dt"], [])}
    nhplug.call = call
    return NHUSBroker("mock")


def test_request_and_states():
    seen = []
    b = server({"20261222": [ROW]}, seen)
    f = b.order_status("812", "KMI", "BUY", 1, 33.65, "2026-12-22")
    assert (f.filled, f.avg_price, f.state) == (1, 33.63, "filled")
    assert seen[0]["sby_dit_cd"] == "0" and "oss_sby_dit_cd" not in seen[0]
    b = server({"20261222": [{**ROW, "cns_qty": 0, "ny_cns_orr_qty": 1, "ato_orr_sts_cd": "2"}]})
    assert b.order_status("812", "KMI", "BUY", 1, 33.65, "2026-12-22").state == "rejected"
    b = server({"20261222": [{k: v for k, v in ROW.items() if k != "cns_qty"}]})
    try:
        b.order_status("812", "KMI", "BUY", 1, 33.65, "2026-12-22")
        raise AssertionError("체결수량이 없으면 오류여야 함")
    except BrokerError:
        pass


def _order(cfg, j):
    j.add_order(cfg.ledger, "BUY", "KMI", "킨더 모건", 1, 33.65, OrderResult(True, "812", ""), "AI")
    ts = (datetime.now().astimezone() - timedelta(days=1)).isoformat(timespec="seconds")
    j.db.execute("UPDATE orders SET ts=?", (ts,))
    j.db.commit()
    return datetime.fromisoformat(ts).astimezone(ZoneInfo("America/New_York")).strftime("%Y%m%d")


def test_stuck_order_recovers_and_alerts_once():
    cfg = us_cfg(tempfile.mkdtemp()).for_market("us")
    j = Journal(cfg.db_path)
    j.use_broker("nh", "us")
    day = _order(cfg, j)
    sent = []
    b = server({})
    def boom(path, body):
        raise RuntimeError("IGW40099")
    b._call = boom
    for _ in range(6):
        fills.reconcile(j, cfg, b, lambda s: None, notify=lambda k, t: sent.append(t))
    assert len(sent) == 1 and "3번 연속 실패" in sent[0], sent
    assert "KMI" not in j.bot_codes("us")
    b = server({day: [ROW]})                                   # 업데이트 뒤: 전날 주문이라도 체결로 반영
    fills.reconcile(j, cfg, b, lambda s: None, notify=lambda k, t: sent.append(t))
    assert "KMI" in j.bot_codes("us") and len(sent) == 1
    o = j.db.execute("SELECT status, filled_qty, fill_price FROM orders").fetchone()
    assert (o["status"], o["filled_qty"], o["fill_price"]) == ("filled", 1, 33.63)
    assert fills.reconcile(j, cfg, b, lambda s: None) == 0      # 두 번 반영하지 않음


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
