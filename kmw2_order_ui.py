"""Read-only KMW-style recommendation cards for the live KMW2 account."""

from datetime import datetime
from decimal import Decimal, InvalidOperation

import pandas as pd
import streamlit as st


MODE_STYLES = {"SF": ("안전모드", "#28a745"), "AG": ("공세모드", "#ff8c00")}
_MOC_TODAY = "오늘 종가 MOC 예정"
_MOC_PAST = "MOC 기한 경과"


def _label(strategy, row):
    label = {"ATR": "ATR70", "R2": "R2", "DONGPA": "기본 동파"}.get(strategy, strategy)
    if row.get("회차") not in (None, "", "-"):
        label += f" · {row['회차']}회차"
    return label


def _is_pending(row):
    quantity = row.get("수량")
    return type(quantity) is not int or quantity <= 0


def moc_sell_date(order, *, order_date, r2_lot=None):
    """Use the actual MOC session or the frozen expiry for a LOC sell."""
    if order.get("side") != "SELL":
        return None
    kind = order.get("order_type")
    if kind == "MOC":
        return order_date
    if kind != "LOC":
        return None
    if order.get("expiry_date"):
        return order["expiry_date"]
    return r2_lot_moc_date(r2_lot) if r2_lot else None


def holding_moc_date(entry_date, max_holding_days):
    """Use the same trading-session counter as the R2 order planner."""
    from atr70_r2_adapter import r2_expiry_date

    try:
        return r2_expiry_date(entry_date, max_holding_days)
    except (TypeError, ValueError):
        return None


def r2_lot_moc_date(lot):
    rules = lot.get("frozen_rules")
    shares = lot.get("shares")
    if type(shares) is int and shares > 0 and isinstance(rules, dict):
        return holding_moc_date(lot.get("entry_date"), rules.get("max_holding_days"))
    return None


def sell_display_dates(now=None):
    """Return the US calendar date and the next session whose close is pending."""
    from kmw_order_plan import ET, completed_trading_date, next_trading_date

    market_now = datetime.now(ET) if now is None else now.astimezone(ET)
    order_session = next_trading_date(completed_trading_date(market_now))
    return market_now.date().isoformat(), order_session.isoformat()


def moc_management(expiry_date, *, market_date, order_session):
    if not expiry_date:
        return "MOC 일정 확인 필요"
    if expiry_date < order_session:
        return _MOC_PAST
    if market_date == expiry_date:
        return _MOC_TODAY
    return f"MOC 예정 {expiry_date}"


def holding_mode(mode):
    return MODE_STYLES.get(mode, ("–", ""))[0]


def style_holdings(rows):
    """Keep the existing scrollable table and apply text color to relevant cells."""
    mode_colors = {label: color for label, color in MODE_STYLES.values()}
    moc_colors = {_MOC_TODAY: "#DC3545", _MOC_PAST: "#DC3545"}
    columns = ["전략", "모드", "매도 관리", "진입일", "수량", "체결가"]
    table = pd.DataFrame(rows, columns=columns)
    return (table.style.apply(lambda col: col.map(mode_colors).fillna("").map(_text_style), subset=["모드"])
            .apply(lambda col: col.map(moc_colors).fillna("").map(_text_style), subset=["매도 관리"]))


def _text_style(color):
    return f"color: {color}; font-weight: bold" if color else ""


def _show_order(strategy, table, row, *, existing=False, review_pending=False):
    side = row["매매"]
    label = _label(strategy, row)
    with st.container(border=True):
        if existing:
            st.info(f"📄 {label} · 저장된 {side} 주문")
        elif review_pending:
            st.info(f"⏳ {label} · 접수 확인 후 {side} 재검토")
        elif _is_pending(row):
            st.info(f"⏳ {label} · {side} 조건 확인 대기")
        elif side == "매수":
            st.success(f"✅ {label} 매수 추천")
        else:
            st.warning(f"📦 {label} 매도 추천")

        order_date = row.get("주문일")
        if not order_date and not existing:
            order_date = table.get("order_date")
        if order_date:
            st.caption(f"📅 미국 주문일: {order_date}")
        if row.get("종목"):
            st.caption(f"종목: {row['종목']}")

        # These are already formatted display terms. In particular a market
        # order's budget price is not an execution price or an order amount.
        kind = str(row.get("유형") or "-")
        price = str(row.get("기준가격") or "-")
        st.info(f"💰 {side}가: {price} ({kind} 주문)")
        price_note = str(row.get("가격설명") or "")
        if price_note and price_note not in price:
            st.caption(price_note)
        quantity = row.get("수량")
        quantity_text = f"{quantity:,}주" if type(quantity) is int and quantity > 0 else str(quantity or "미정")
        st.info(f"📦 {side}주식수: {quantity_text}")

        mode = row.get("모드")
        if mode in MODE_STYLES:
            mode_name, mode_color = MODE_STYLES[mode]
            st.caption(f'<span style="color: {mode_color}; font-weight: bold">모드: {mode} ({mode_name})</span>',
                       unsafe_allow_html=True)
        if side == "매도":
            if row.get("매수일"):
                st.caption(f"매수체결일: {row['매수일']}")
            if row.get("매수가") not in (None, "", "-"):
                st.caption(f"매수가: {row['매수가']}")
            if row.get("MOC일"):
                moc_label = "MOC 주문일" if existing and kind == "MOC" else "MOC 예정일"
                condition_note = " · 미청산 시 종가 시장가" if kind == "LOC" else ""
                st.markdown(f"**{moc_label} (미국): {row['MOC일']}**{condition_note}")
        if row.get("조건"):
            st.caption(f"조건: {row['조건']}")
        if review_pending and not existing:
            st.caption("상태: 기존 주문 접수 확인 후 재검토")
        elif row.get("상태"):
            st.caption(f"상태: {row['상태']}")
        if row.get("주문번호"):
            st.caption(f"주문번호: {row['주문번호']}")


def show_order_recommendations(tables, *, waiting=False, signal_available=True, mixed_phase=None, error_code=None):
    """Present supplied rows without querying, mutating or dispatching anything."""
    tables = tables if isinstance(tables, dict) else {}
    entries = []
    for strategy in (("DONGPA",) if "DONGPA" in tables else ()) + ("ATR", "R2"):
        table = tables.get(strategy)
        if not isinstance(table, dict):
            table = {}
        rows = table.get("rows")
        rows = rows if isinstance(rows, list) else []
        entries.append((strategy, table, [row for row in rows if isinstance(row, dict)]))

    uncertain_statuses = ("접수 여부 확인 필요", "접수 확인 중", "UNKNOWN", "SENDING")
    review_pending = mixed_phase in {"UNKNOWN", "UNKNOWN_SUBMISSION"} or error_code == "UNKNOWN_SUBMISSION" or any(
        row.get("기존주문") and any(status in str(row.get("상태") or "") for status in uncertain_statuses)
        for _, _, rows in entries for row in rows)
    st.subheader("📋 주문일 기준 매매 추천")
    if review_pending:
        st.warning("접수 여부 확인이 필요한 주문이 있습니다. 기존 주문을 확인한 뒤 신규 주문안을 재검토하세요.")
    if waiting:
        st.caption("실계좌 시작 조건 확인 대기 · 신규 주문 없음")
    elif not signal_available:
        st.warning("최신 신호 확인 불가 · 저장된 주문은 현재 신규 추천이 아닙니다.")

    buy_column, sell_column = st.columns(2)
    for side, column, heading in (("매수", buy_column, "🟢 매수 추천"),
                                  ("매도", sell_column, "🔴 매도 추천")):
        with column:
            st.subheader(heading)
            drafts, receipts = [], []
            for strategy, table, rows in entries:
                for row in rows:
                    if row.get("매매") != side:
                        continue
                    if row.get("기존주문"):
                        receipts.append((strategy, table, row))
                    elif not waiting and signal_available:
                        drafts.append((strategy, table, row))

            ready = [item for item in drafts if not _is_pending(item[2])]
            pending = [item for item in drafts if _is_pending(item[2])]
            if ready:
                st.info(f"⏳ {side} 주문안 재검토 대기: {len(ready)}건" if review_pending
                        else f"📋 신규 {side} 추천: {len(ready)}건")
            elif not pending and not receipts:
                if waiting or not signal_available:
                    st.info(f"⏳ {side} 추천 확인 대기")
                else:
                    st.info(f"현재 {side} 추천이 없습니다.")

            for strategy, table, row in ready + pending:
                _show_order(strategy, table, row, review_pending=review_pending)
            if receipts:
                with st.expander(f"📋 저장된 {side} 주문 기록: {len(receipts)}건", expanded=False):
                    st.caption("저장된 주문 기록의 미국 주문일과 접수·체결 상태를 확인해 주세요.")
                    for strategy, table, row in receipts:
                        _show_order(strategy, table, row, existing=True)

            shown = {strategy for strategy, _, _ in drafts + receipts}
            for strategy, table, _ in entries:
                if strategy not in shown:
                    label = {"ATR": "ATR70", "R2": "R2", "DONGPA": "기본 동파"}.get(strategy, strategy)
                    message = (table.get("message") or "현재 주문이 없습니다."
                               if side == "매수" or waiting or not signal_available
                               else "현재 매도 주문안이 없습니다.")
                    st.caption(f"{label}: {message}")


def dongpa_order_table(plan, snapshot, *, signal_available=True):
    """Present the independent default-strategy plan beside carried exits."""
    plan = plan if isinstance(plan, dict) else {}
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    rows = []
    for order in (plan.get("orders") or []) if signal_available else []:
        if not isinstance(order, dict) or order.get("side") not in {"BUY", "SELL"}:
            continue
        buying = order["side"] == "BUY"
        kind = order.get("order_type")
        price = "종가 시장가" if kind == "MOC" else "-"
        try:
            amount = Decimal(str(order.get("price")))
            if kind == "LOC" and amount.is_finite() and amount > 0:
                price = f"${amount:,.2f}"
        except (InvalidOperation, TypeError, ValueError):
            pass
        position = snapshot.get(order.get("position_key"), {}) if not buying else {}
        position = position if isinstance(position, dict) else {}
        entry = plan.get("buy_entry_rules", {}) if buying else position
        entry = entry if isinstance(entry, dict) else {}
        rows.append({"매매": "매수" if buying else "매도", "유형": kind, "기준가격": price,
                     "수량": order.get("quantity"), "회차": order.get("round"), "종목": order.get("ticker", "SOXL"),
                     "모드": entry.get("mode", plan.get("mode") if buying else None),
                     "주문일": plan.get("order_date"), "기존주문": False,
                     "매수일": order.get("buy_date") or (order.get("position_key", "").split("_", 1)[-1] if position else None),
                     "MOC일": moc_sell_date(order, order_date=plan.get("order_date")),
                     "조건": "종가가 주문가 이하이면 매수" if buying else "보유 만기 종가 청산" if kind == "MOC" else "종가가 주문가 이상이면 매도",
                     "상태": "기본 동파매매 표시용 주문안 · 실제 접수·체결 별도 확인"})
    return {"label": "기본 동파 주문표", "source": "기본 동파 표시용 주문안", "rows": rows,
            "message": "배정된 현금으로 기본 동파매매를 운용합니다." if signal_available else "최신 기본 동파 주문안 확인 대기",
            "order_date": plan.get("order_date")}
