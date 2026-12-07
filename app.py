import streamlit as st
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import json
import os
import sys
import io
import html
import hashlib
import math
import re
from copy import deepcopy
from contextlib import redirect_stdout
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Optional
import plotly.graph_objects as go
import requests as _requests
import base64

# Force redeploy - snapshot resume refresh 2026-06-24
import plotly.express as px
from plotly.subplots import make_subplots

# ensure local mos_quant modules take precedence
CURRENT_DIR = Path(__file__).resolve().parent
if str(CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(CURRENT_DIR))

# 기존 SOXLQuantTrader 클래스 import
from soxl_quant_system import SOXLQuantTrader, calculate_cash_limited_order


def _ensure_current_strategy_class():
    """Refresh an imported pre-deployment strategy only when it lacks support."""
    global SOXLQuantTrader, calculate_cash_limited_order
    if not callable(getattr(SOXLQuantTrader, "restore_real_positions", None)):
        import importlib
        import soxl_quant_system as strategy

        importlib.invalidate_caches()
        strategy = importlib.reload(strategy)
        current_class = strategy.SOXLQuantTrader
        if not callable(getattr(current_class, "restore_real_positions", None)):
            raise RuntimeError("최신 계좌 복원 기능을 불러오지 못했습니다.")
        SOXLQuantTrader = current_class
        calculate_cash_limited_order = strategy.calculate_cash_limited_order
    return SOXLQuantTrader


_ensure_current_strategy_class()

APP_COMPOUNDING_ENABLED = True
APP_PROFIT_COMPOUNDING_RATE = 0.70
APP_LOSS_COMPOUNDING_RATE = 0.20
APP_COMPOUNDING_SETTLEMENT_DAYS = 7
APP_COMPOUNDING_RENEWAL_DAYS = 10
MA_ALIGNMENT_SWITCH_KEY = "ma_alignment_switch_enabled"
ATR70_R2_SWITCH_KEY = "atr70_r2_mix_enabled"
ATR70_R2_STATE_KEY = "atr70_r2"


def configure_app_trader(
    trader: SOXLQuantTrader,
    ma_alignment_enabled: Optional[bool] = None,
) -> SOXLQuantTrader:
    if hasattr(trader, "set_profit_loss_compounding"):
        trader.set_profit_loss_compounding(
            enabled=APP_COMPOUNDING_ENABLED,
            profit_rate=APP_PROFIT_COMPOUNDING_RATE,
            loss_rate=APP_LOSS_COMPOUNDING_RATE,
            settlement_delay_days=APP_COMPOUNDING_SETTLEMENT_DAYS,
            renewal_days=APP_COMPOUNDING_RENEWAL_DAYS,
        )
    # Keep the old argument for callers retained across deployments. The
    # standalone V1.1-R opt-in is retired; mixed R2 chooses its own rules.
    if hasattr(trader, "set_ma_alignment_switch"):
        trader.set_ma_alignment_switch(False)
    return trader


def _upgrade_session_trader():
    """Keep user state while replacing a trader retained across deployments."""
    current_class = _ensure_current_strategy_class()
    previous = st.session_state.get("trader")
    if previous is None:
        return None
    if (type(previous) is current_class
            and callable(getattr(previous, "restore_real_positions", None))
            and hasattr(previous, "_broker_confirmed_positions")
            and hasattr(previous, "_broker_sync_metadata")):
        # A long-lived browser must retire its old opt-in too. Calling the
        # full configurator here would reset its compounding ledger.
        was_enabled = bool(getattr(previous, "ma_alignment_switch_enabled", False))
        previous.set_ma_alignment_switch(False)
        if was_enabled:
            previous.clear_cache()
        return previous

    upgraded = current_class(
        initial_capital=st.session_state.initial_capital,
        sf_config=st.session_state.get("sf_config"),
        ag_config=st.session_state.get("ag_config"),
        auto_update_rsi=False,
    )
    # Fresh initialization supplies newly introduced fields. Retain the user's
    # portfolio and settings; the recommendation then restores its saved facts.
    previous_state = deepcopy(vars(previous))
    previous_state.pop("restore_real_positions", None)
    upgraded.__dict__.update(previous_state)
    configure_app_trader(upgraded)
    upgraded.clear_cache()
    st.session_state.trader = upgraded
    return upgraded

# 페이지 설정
st.set_page_config(
    page_title="SOXL 퀀트투자 시스템",
    page_icon="📈",
    layout="wide"
)

# 커스텀 CSS - 모바일 최적화
st.markdown("""
<style>
    /* 메인 헤더 */
    .main-header {
        font-size: 2rem;
        font-weight: bold;
        color: #1f77b4;
        text-align: center;
        margin-bottom: 1.5rem;
    }
    
    /* 모바일에서 헤더 크기 조정 */
    @media (max-width: 768px) {
        .main-header {
            font-size: 1.5rem;
            margin-bottom: 1rem;
        }
    }
    
    .metric-card {
        background-color: #f0f2f6;
        padding: 0.8rem;
        border-radius: 0.5rem;
        border-left: 4px solid #1f77b4;
        margin-bottom: 0.5rem;
    }
    
    .success-card {
        background-color: #d4edda;
        border-left-color: #28a745;
    }
    
    .warning-card {
        background-color: #fff3cd;
        border-left-color: #ffc107;
    }
    
    .danger-card {
        background-color: #f8d7da;
        border-left-color: #dc3545;
    }
    
    .mode-sf {
        color: #28a745;
        font-weight: bold;
    }
    
    .mode-ag {
        color: #ff8c00;
        font-weight: bold;
    }
    
    /* 모바일 설정 패널 */
    .mobile-settings-panel {
        margin-bottom: 1rem;
    }

    .seed-entry {
        margin: 0.35rem 0 0.9rem 0;
    }

    .seed-entry-date {
        line-height: 1.35;
        margin-bottom: 0.25rem;
    }

    .seed-entry-amount-line {
        display: flex;
        align-items: center;
        gap: 0.55rem;
        flex-wrap: nowrap;
    }

    .seed-entry-amount {
        line-height: 1.35;
        white-space: nowrap;
    }

    .seed-entry-amount.negative {
        color: #ff6b6b;
    }

    .seed-delete-link {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 2.1rem;
        height: 2.1rem;
        flex: 0 0 2.1rem;
        border-radius: 0.45rem;
        background: #4a4a4a;
        color: #f2f4f8 !important;
        text-decoration: none !important;
        font-size: 1rem;
        line-height: 1;
    }

    .seed-delete-link:hover {
        background: #5a5a5a;
        color: #ffffff !important;
        text-decoration: none !important;
    }
    
    /* 모바일에서 빈 입력 필드 숨기기 */
    @media (max-width: 768px) {
        /* number_input의 빈 라벨 숨기기 */
        .stNumberInput > div > div > div > label {
            display: none !important;
        }
        
        /* date_input의 빈 라벨 숨기기 */
        .stDateInput > div > div > div > label {
            display: none !important;
        }
        
        /* 빈 div 요소들 숨기기 */
        div[data-testid="stNumberInput"] > div > div > div:empty,
        div[data-testid="stDateInput"] > div > div > div:empty {
            display: none !important;
        }
    }
    
    /* 사이드바 완전히 숨기기 (모든 화면) */
    [data-testid="stSidebar"] {
        display: none !important;
    }
    
    /* 메인 컨텐츠 전체 너비 사용 */
    .main .block-container {
        padding-left: 1rem;
        padding-right: 1rem;
        max-width: 100%;
    }
    
    /* 모바일 최적화 */
    @media (max-width: 768px) {
        /* 메트릭 카드 크기 조정 */
        .metric-card {
            padding: 0.6rem;
            font-size: 0.9rem;
        }
        
        /* Metric 글씨 크기 조정 (날짜, RSI, 현재가) */
        [data-testid="stMetric"] {
            font-size: 0.85rem !important;
        }
        
        [data-testid="stMetric"] > div {
            font-size: 0.85rem !important;
        }
        
        [data-testid="stMetric"] > div > div > div {
            font-size: 0.9rem !important;
        }
        
        [data-testid="stMetric"] > div > div > div > div {
            font-size: 1.1rem !important;
        }
        
        /* 버튼 크기 조정 */
        .seed-entry {
            margin: 0.4rem 0 1rem 0;
        }

        .seed-entry-amount-line {
            gap: 0.5rem;
        }

        .seed-delete-link {
            width: 1.9rem;
            height: 1.9rem;
            flex-basis: 1.9rem;
            font-size: 0.9rem;
        }

        .stButton > button {
            font-size: 1rem;
        }
        
        /* 탭 크기 조정 */
        .stTabs [data-baseweb="tab-list"] {
            gap: 0.5rem;
        }
        
        .stTabs [data-baseweb="tab"] {
            height: 2.5rem;
            font-size: 0.9rem;
        }
        
        /* 데이터프레임 스크롤 최적화 */
        .stDataFrame {
            font-size: 0.8rem;
        }
        
        /* 메인 컨텐츠 전체 너비 사용 */
        .main .block-container {
            padding-left: 1rem;
            padding-right: 1rem;
        }
        
        /* 로딩 스피너 최적화 */
        .stSpinner {
            margin: 2rem auto;
        }
        
        /* 폼 최적화 */
        .stForm {
            margin-bottom: 1rem;
        }
    }
    
    /* 매우 작은 화면 (스마트폰 세로) */
    @media (max-width: 480px) {
        .main-header {
            font-size: 1.2rem;
        }
        
        .metric-card {
            padding: 0.4rem;
            font-size: 0.8rem;
        }
        
        .stTabs [data-baseweb="tab"] {
            height: 2rem;
            font-size: 0.8rem;
            padding: 0.2rem 0.4rem;
        }
    }
</style>
""", unsafe_allow_html=True)

# --- GitHub API 기반 스냅샷 영구 저장 ---
_GH_REPO = "mwk1134/mos_quant"
_GH_SNAPSHOT_PATH = "data/positions_snapshots.json"
_PRESET_CONFIGS_KEY = "_preset_configs"
_PRESET_NAMES = ("KMW", "JEH", "KMW2", "JEH2", "KHW")
_MAX_MDD_KEY = "maxMdd"
_MDD_CALCULATION_VERSION = "full_history_v1"

def _gh_token() -> str:
    """Streamlit secrets 또는 환경변수에서 GitHub 토큰 가져오기"""
    try:
        return st.secrets["GITHUB_TOKEN"]
    except Exception:
        return os.environ.get("GITHUB_TOKEN", "")

def _gh_headers():
    token = _gh_token()
    if not token:
        return None
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

def _without_kmw3(data):
    """Remove the retired preset without changing any other stored records."""
    configs = data.get(_PRESET_CONFIGS_KEY)
    has_config = isinstance(configs, dict) and "KMW3" in configs
    if "KMW3" not in data and not has_config:
        return data
    updated = dict(data)
    updated.pop("KMW3", None)
    if has_config:
        updated[_PRESET_CONFIGS_KEY] = dict(configs)
        updated[_PRESET_CONFIGS_KEY].pop("KMW3")
    return updated


def _gh_load_all_snapshots() -> tuple:
    """GitHub에서 전체 스냅샷 JSON 로드. (data_dict, sha) 반환"""
    headers = _gh_headers()
    if not headers:
        return {}, None
    try:
        url = f"https://api.github.com/repos/{_GH_REPO}/contents/{_GH_SNAPSHOT_PATH}"
        resp = _requests.get(url, headers=headers, timeout=10)
        if resp.status_code == 200:
            info = resp.json()
            content = base64.b64decode(info["content"]).decode("utf-8")
            return _without_kmw3(json.loads(content)), info["sha"]
        return {}, None
    except Exception as e:
        print(f"⚠️ GitHub 스냅샷 로드 실패: {e}")
        return {}, None

def _gh_save_all_snapshots(data: dict, sha: str = None) -> tuple:
    """GitHub에 전체 스냅샷 JSON 저장. (성공여부, 에러메시지) 반환"""
    headers = _gh_headers()
    if not headers:
        return False, "GITHUB_TOKEN이 설정되지 않았습니다. Streamlit Secrets에 추가해주세요."
    try:
        url = f"https://api.github.com/repos/{_GH_REPO}/contents/{_GH_SNAPSHOT_PATH}"
        # sha가 없으면 GET으로 현재 파일 정보 조회 (업데이트 시 필수)
        if not sha:
            get_resp = _requests.get(url, headers=headers, timeout=10)
            if get_resp.status_code == 200:
                sha = get_resp.json().get("sha")
        content_bytes = json.dumps(_without_kmw3(data), ensure_ascii=False, indent=2).encode("utf-8")
        body = {
            "message": f"snapshot update {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            "content": base64.b64encode(content_bytes).decode("ascii"),
        }
        if sha:
            body["sha"] = sha
        resp = _requests.put(url, headers=headers, json=body, timeout=10)
        if resp.status_code in (200, 201):
            return True, ""
        err = resp.json() if resp.text else {}
        msg = err.get("message", resp.text[:200])
        return False, f"GitHub API 오류 ({resp.status_code}): {msg}"
    except Exception as e:
        return False, str(e)

def _load_all_snapshots_fallback(prefer_local: bool = False) -> dict:
    """GitHub API 실패 시 raw URL 또는 로컬 파일에서 전체 스냅샷 JSON 로드."""
    def load_local() -> dict:
        path = Path(__file__).resolve().parent / _GH_SNAPSHOT_PATH
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        return {}

    def load_raw() -> dict:
        url = f"https://raw.githubusercontent.com/{_GH_REPO}/main/{_GH_SNAPSHOT_PATH}?ts={int(datetime.now().timestamp())}"
        resp = _requests.get(url, timeout=5)
        if resp.status_code == 200:
            return json.loads(resp.text)
        return {}

    loaders = (load_local, load_raw) if prefer_local else (load_raw, load_local)
    for loader in loaders:
        try:
            data = loader()
            if data:
                return _without_kmw3(data)
        except Exception:
            pass
    return {}

def _write_local_all_snapshots(data: dict) -> None:
    """로컬 fallback 파일에 전체 스냅샷 JSON 저장."""
    local_path = Path(__file__).resolve().parent / _GH_SNAPSHOT_PATH
    local_path.parent.mkdir(parents=True, exist_ok=True)
    with open(local_path, "w", encoding="utf-8") as f:
        json.dump(_without_kmw3(data), f, ensure_ascii=False, indent=2)

def _load_snapshot_fallback(preset_name: str) -> dict:
    """GitHub 실패 시 raw URL 또는 로컬 파일에서 로드"""
    return _load_all_snapshots_fallback().get(preset_name, {})

def load_preset_snapshot(preset_name: str) -> dict:
    """특정 프리셋의 스냅샷 로드. GitHub를 원천으로 사용하고 로컬은 네트워크 실패 시 fallback."""
    if preset_name == "KMW3":
        return {}
    # Streamlit 서버의 로컬 파일은 이전 실행에서 자동 저장된 값이 남을 수 있다.
    # 먼저 GitHub의 영구 스냅샷을 읽어 stale 로컬 캐시가 실제 수량을 덮지 못하게 한다.
    all_data, sha = _gh_load_all_snapshots()
    st.session_state._gh_snapshot_sha = sha
    st.session_state._gh_snapshot_all = all_data
    result = all_data.get(preset_name, {})
    if not result:
        result = _load_snapshot_fallback(preset_name)
        if result:
            all_data[preset_name] = result
            st.session_state._gh_snapshot_all = all_data
    # 사용자별 opt-in은 프리셋 설정이 원천값이다. 오래된 포지션 스냅샷의
    # 메타데이터가 방금 저장한 선택을 되돌리지 않도록 현재 프리셋 값을 덮어쓴다.
    preset_config = st.session_state.get(f"{str(preset_name).lower()}_preset")
    if isinstance(result, dict) and result and isinstance(preset_config, dict):
        result = dict(result or {})
        result[MA_ALIGNMENT_SWITCH_KEY] = bool(
            preset_config.get(MA_ALIGNMENT_SWITCH_KEY, False)
        )
        if preset_name == "KMW2":
            saved_configs = all_data.get(_PRESET_CONFIGS_KEY, {})
            saved_config = saved_configs.get("KMW2", {}) if isinstance(saved_configs, dict) else {}
            mixed_enabled = bool(saved_config.get("atr70_r2_mix_enabled", preset_config.get("atr70_r2_mix_enabled", False)))
            result["atr70_r2_mix_enabled"] = bool(
                mixed_enabled
            )
            st.session_state.kmw2_preset["atr70_r2_mix_enabled"] = mixed_enabled
            if st.session_state.get("active_preset") == "KMW2":
                st.session_state["atr70_r2_mix_enabled"] = mixed_enabled
    return result

def _is_market_trading_day() -> bool:
    """미국 시장이 거래일인지 확인 (주말/휴장일이면 False). 스냅샷 저장 시 사용."""
    trader = st.session_state.get('trader')
    if not trader:
        return False
    et_now = trader.get_us_eastern_now()
    return trader.is_trading_day(et_now)

def _snapshot_max_date(snapshot: dict) -> str:
    """스냅샷 키에서 가장 최신 매수일(YYYY-MM-DD)을 반환."""
    if not snapshot:
        return ""
    dates = []
    for key in snapshot.keys():
        if "_" not in key:
            continue
        _, date_str = key.split("_", 1)
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except Exception:
            continue
        dates.append(date_str)
    return max(dates) if dates else ""

def _is_snapshot_position(key: str, value: object) -> bool:
    if not isinstance(key, str) or "_" not in key or not isinstance(value, dict):
        return False
    _, date_str = key.split("_", 1)
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
        return int(value.get("shares", 0) or 0) > 0
    except Exception:
        return False

def _snapshot_has_positions(snapshot: dict) -> bool:
    return any(
        _is_snapshot_position(key, value)
        for key, value in (snapshot or {}).items()
    )

def _snapshot_position_items(snapshot: dict) -> list:
    return [
        (key, value)
        for key, value in (snapshot or {}).items()
        if _is_snapshot_position(key, value)
    ]

def _snapshot_max_mdd(snapshot: dict) -> dict:
    if not isinstance(snapshot, dict):
        return {}
    raw = snapshot.get(_MAX_MDD_KEY)
    if not isinstance(raw, dict):
        return {}
    try:
        percent = float(raw.get("percent", 0.0) or 0.0)
    except Exception:
        percent = 0.0
    if percent <= 0:
        return {}
    result = dict(raw)
    result["percent"] = percent
    return result

def _snapshot_max_mdd_percent(snapshot: dict) -> float:
    return float(_snapshot_max_mdd(snapshot).get("percent", 0.0) or 0.0)

def _merge_snapshot_max_mdd(snapshot: dict, previous_snapshot: dict) -> dict:
    if not isinstance(snapshot, dict):
        return snapshot
    current_info = _snapshot_max_mdd(snapshot)
    previous_info = _snapshot_max_mdd(previous_snapshot)
    current_version = current_info.get("calculationVersion")
    previous_version = previous_info.get("calculationVersion")
    if previous_info and not current_info:
        snapshot[_MAX_MDD_KEY] = previous_info
    elif (
        previous_info
        and current_version == previous_version
        and previous_info.get("percent", 0.0) > current_info.get("percent", 0.0)
    ):
        snapshot[_MAX_MDD_KEY] = previous_info
    return snapshot

def _make_max_mdd_record(
    preset_name: str,
    mdd_info: dict,
    current_price: Optional[float] = None,
) -> dict:
    try:
        percent = float((mdd_info or {}).get("mdd_percent", 0.0) or 0.0)
    except Exception:
        percent = 0.0
    if percent <= 0:
        return {}

    record = {
        "percent": round(percent, 4),
        "date": str((mdd_info or {}).get("mdd_date") or datetime.now().strftime("%Y-%m-%d")),
        "updatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "preset": str(preset_name or ""),
    }
    calculation_version = str((mdd_info or {}).get("calculation_version") or "").strip()
    if calculation_version:
        record["calculationVersion"] = calculation_version
    if (mdd_info or {}).get("mdd_value") is not None:
        record["value"] = float((mdd_info or {}).get("mdd_value") or 0.0)
    if (mdd_info or {}).get("mdd_peak_date"):
        record["peakDate"] = str((mdd_info or {}).get("mdd_peak_date"))
    if (mdd_info or {}).get("overall_peak_value") is not None:
        record["peakValue"] = float((mdd_info or {}).get("overall_peak_value") or 0.0)
    if current_price is not None:
        try:
            record["soxlPrice"] = round(float(current_price), 4)
        except Exception:
            pass
    return record

def _apply_max_mdd_record(snapshot: dict, record: dict) -> bool:
    if not isinstance(snapshot, dict) or not isinstance(record, dict):
        return False
    try:
        new_percent = float(record.get("percent", 0.0) or 0.0)
    except Exception:
        new_percent = 0.0
    current = _snapshot_max_mdd(snapshot)
    new_version = record.get("calculationVersion")
    current_version = current.get("calculationVersion")
    if new_version and new_version != current_version:
        snapshot[_MAX_MDD_KEY] = record
        return True
    if new_percent <= _snapshot_max_mdd_percent(snapshot):
        return False
    snapshot[_MAX_MDD_KEY] = record
    return True

def _record_snapshot_max_mdd(
    preset_name: str,
    snapshot: dict,
    mdd_info: dict,
    current_price: Optional[float] = None,
) -> tuple:
    if not preset_name or not isinstance(snapshot, dict):
        return snapshot, _snapshot_max_mdd(snapshot), False
    record = _make_max_mdd_record(preset_name, mdd_info, current_price)
    changed = _apply_max_mdd_record(snapshot, record)
    return snapshot, _snapshot_max_mdd(snapshot), changed

def _calculate_trader_live_mdd_info(
    trader: SOXLQuantTrader,
    sim_result: dict,
    snapshot: dict,
) -> tuple:
    try:
        soxl_data = trader.get_stock_data("SOXL", "1mo")
        if soxl_data is None or len(soxl_data) == 0:
            return {}, None
        current_price = float(soxl_data.iloc[-1]["Close"])
        current_date = soxl_data.index[-1].strftime("%Y-%m-%d")
        total_position_value = sum(
            float(pos.get("shares", 0) or 0) * current_price
            for pos in trader.positions
        )
        total_invested = sum(float(pos.get("amount", 0.0) or 0.0) for pos in trader.positions)
        portfolio = {
            "total_invested": total_invested,
            "total_position_value": total_position_value,
            "unrealized_pnl": total_position_value - total_invested,
            "available_cash": float(getattr(trader, "available_cash", 0.0) or 0.0),
            "total_portfolio_value": float(getattr(trader, "available_cash", 0.0) or 0.0) + total_position_value,
        }
        mdd_records = _build_portfolio_mdd_records(
            sim_result,
            portfolio,
            snapshot,
            current_date,
            trader.positions,
        )
        return trader.calculate_mdd(mdd_records), current_price
    except Exception:
        return {}, None

def _calculate_preset_full_history_mdd(preset: dict) -> dict:
    """Calculate MDD from the preset's complete daily equity curve."""
    try:
        trader = SOXLQuantTrader(
            initial_capital=preset['initial_capital'],
            sf_config=st.session_state.get('sf_config'),
            ag_config=st.session_state.get('ag_config'),
            auto_update_rsi=False,
        )
        configure_app_trader(
            trader,
            ma_alignment_enabled=bool(
                preset.get(MA_ALIGNMENT_SWITCH_KEY, False)
            ),
        )
        trader.session_start_date = preset.get('session_start_date')
        trader.set_seed_increases(preset.get('seed_increases') or [])
        if st.session_state.get('test_today_override'):
            trader.set_test_today(st.session_state.test_today_override)
        trader.clear_cache()
        result = trader.simulate_from_start_to_today(
            preset.get('session_start_date'), quiet=True
        )
        if not isinstance(result, dict) or result.get('error'):
            return {}
        records = result.get('daily_records') or []
        if not records:
            return {}
        result = trader.calculate_mdd(records)
        result["calculation_version"] = _MDD_CALCULATION_VERSION
        return result
    except Exception:
        return {}

def _is_manual_cash_locked_snapshot(snapshot: dict) -> bool:
    return (
        isinstance(snapshot, dict)
        and bool(snapshot.get("manual_cash_lock"))
        and snapshot.get("available_cash") is not None
        and not _snapshot_has_positions(snapshot)
    )

def _should_auto_save_snapshot(previous_snapshot: dict, current_snapshot: dict) -> bool:
    """거래일이거나 확정 종가 반영으로 스냅샷이 새 날짜까지 진행됐으면 자동 저장."""
    if not current_snapshot:
        return False
    # The account refresher owns confirmed fills and compounding. A page view
    # may calculate recommendations, but must not replace that checkpoint.
    if "broker_sync" in (previous_snapshot or {}):
        return False
    if current_snapshot == (previous_snapshot or {}):
        return False
    if _snapshot_max_mdd_percent(current_snapshot) > _snapshot_max_mdd_percent(previous_snapshot or {}):
        return True
    if current_snapshot.get("pending_buy") != (previous_snapshot or {}).get("pending_buy"):
        return True
    prev_has_positions = _snapshot_has_positions(previous_snapshot)
    curr_has_positions = _snapshot_has_positions(current_snapshot)
    if _is_manual_cash_locked_snapshot(previous_snapshot) and not curr_has_positions:
        return False
    if current_snapshot.get("compound_settlements") != (previous_snapshot or {}).get(
        "compound_settlements"
    ):
        return True
    prev_position_keys = {
        key for key, value in (previous_snapshot or {}).items()
        if _is_snapshot_position(key, value)
    }
    curr_position_keys = {
        key for key, value in (current_snapshot or {}).items()
        if _is_snapshot_position(key, value)
    }
    # A confirmed fill can remove one stale lot while other lots remain. Persist
    # that state transition even on weekends, when max(position buy dates) may
    # stay unchanged and the normal trading-day gate is false.
    if prev_position_keys != curr_position_keys:
        return True
    # Entry-mode corrections must persist even when no new fill/date exists.
    # Otherwise the next refresh restores the stale target and holding period.
    strategy_fields = ("mode", "buy_threshold", "sell_threshold", "max_hold_days", "strategy_name")
    for key in curr_position_keys:
        if any(
            current_snapshot[key].get(field) != previous_snapshot[key].get(field)
            for field in strategy_fields
        ):
            return True
    if prev_has_positions and not curr_has_positions:
        return True
    if current_snapshot.get("available_cash") is not None and not curr_has_positions:
        return True
    if _is_market_trading_day():
        return True
    return _snapshot_max_date(current_snapshot) > _snapshot_max_date(previous_snapshot or {})

def get_preset_configs() -> dict:
    """저장된 전체 프리셋 설정을 반환."""
    return {
        "KMW": st.session_state.kmw_preset,
        "JEH": st.session_state.jeh_preset,
        "KMW2": st.session_state.kmw2_preset,
        "JEH2": st.session_state.jeh2_preset,
        "KHW": st.session_state.khw_preset,
    }

def _preserve_position_strategy_fields(
    payload: dict,
    position: dict,
    saved_position: Optional[dict] = None,
) -> dict:
    """Keep the entry-time strategy rules attached to a persisted position."""
    saved_position = saved_position if isinstance(saved_position, dict) else {}
    for field in ("buy_threshold", "sell_threshold"):
        value = position.get(field)
        if value is None:
            value = saved_position.get(field)
        if value is not None:
            payload[field] = float(value)
    value = position.get("max_hold_days")
    if value is None:
        value = saved_position.get("max_hold_days")
    if value is not None:
        payload["max_hold_days"] = int(value)
    value = position.get("strategy_name")
    if value is None:
        value = saved_position.get("strategy_name")
    if value:
        payload["strategy_name"] = str(value)
    return payload


def _serialize_compound_settlements(settlements: list) -> list:
    """Convert pending compounding settlements into JSON-safe snapshot rows."""
    serialized = []
    for settlement in settlements or []:
        if not isinstance(settlement, dict):
            continue
        try:
            trade_date = pd.Timestamp(settlement.get("trade_date"))
            settlement_date = pd.Timestamp(settlement.get("settlement_date"))
            pnl = float(settlement.get("pnl"))
            if pd.isna(trade_date) or pd.isna(settlement_date) or not np.isfinite(pnl):
                continue
        except Exception:
            continue
        serialized.append({
            "trade_date": trade_date.strftime("%Y-%m-%d"),
            "settlement_date": settlement_date.strftime("%Y-%m-%d"),
            "pnl": pnl,
        })
    return serialized


def _preserve_broker_snapshot_metadata(snapshot: dict, previous_snapshot: dict) -> dict:
    """Keep the actual-execution cursor and confirmed session checkpoint."""
    if "manual_buy_confirmations" in (previous_snapshot or {}):
        snapshot["manual_buy_confirmations"] = deepcopy(previous_snapshot["manual_buy_confirmations"])
    for key in ("atr70_r2", "atr70_r2_mix_enabled", "atr70_r2_status", "strategyHistory", "strategyTransition"):
        if key in (previous_snapshot or {}):
            snapshot[key] = deepcopy(previous_snapshot[key])
    if "broker_sync" not in (previous_snapshot or {}):
        return snapshot
    for key in ("broker_sync", "compound_trading_days", "as_of_date", "cash_snapshot_date"):
        if key in previous_snapshot:
            snapshot[key] = deepcopy(previous_snapshot[key])
    return snapshot


def _broker_snapshot_write_allowed(snapshot: dict, latest_snapshot: dict) -> bool:
    """A stale page or a settings reset cannot erase newer confirmed fills."""
    if not isinstance(snapshot, dict):
        return False
    for key in ("strategyHistory", "strategyTransition"):
        if snapshot.get(key) != (latest_snapshot or {}).get(key):
            return False
    transition = (latest_snapshot or {}).get("strategyTransition")
    if (isinstance(transition, dict) and transition.get("mode") == "DONGPA"
            and "atr70_r2" in snapshot and "atr70_r2" not in (latest_snapshot or {})):
        return False
    if "atr70_r2" in (latest_snapshot or {}) or (latest_snapshot or {}).get("atr70_r2_mix_enabled", False):
        # The live mixed ledger belongs to the execution engine.  A settings
        # page may mirror preferences, but cannot replace its cash or lots with
        # a simulated legacy portfolio, even before the first mixed execution.
        if not isinstance(snapshot, dict):
            return False
        protected_keys = (set(snapshot) | set(latest_snapshot)) - {"maxMdd"}
        if any(snapshot.get(key) != latest_snapshot.get(key) for key in protected_keys):
            return False
    if "broker_sync" not in (latest_snapshot or {}):
        return True
    if not (
        isinstance(snapshot, dict) and bool(snapshot)
        and snapshot.get("broker_sync") == latest_snapshot["broker_sync"]
        and snapshot.get("as_of_date") == latest_snapshot.get("as_of_date")
    ):
        return False
    try:
        checkpoint = datetime.strptime(snapshot["as_of_date"], "%Y-%m-%d").date()
        for key, position in snapshot.items():
            if not isinstance(position, dict) or "shares" not in position:
                continue
            match = re.fullmatch(r"[1-9][0-9]*_([0-9]{4}-[0-9]{2}-[0-9]{2})", key)
            if not match or datetime.strptime(match[1], "%Y-%m-%d").date() > checkpoint:
                return False
        previous = latest_snapshot.get("manual_buy_confirmations", [])
        proposed = snapshot.get("manual_buy_confirmations", [])
        if not isinstance(previous, list) or not isinstance(proposed, list):
            return False
        # A concurrent page may have added another mapping without changing the
        # execution checkpoint. A retry must not erase that unprocessed input.
        return all(entry in proposed for entry in previous)
    except (KeyError, TypeError, ValueError):
        return False


def _manual_buy_confirmation_rule_defaults(snapshot: dict, recommendation: dict,
                                           current_config: dict, trade_date: str) -> tuple:
    """Prefer the selected day's saved rules and flag other dates for review."""
    pending = (snapshot or {}).get("pending_buy")
    pending = pending if isinstance(pending, dict) else {}
    matching_day = pending.get("order_date") == trade_date
    matching_pending = False
    if matching_day:
        try:
            _manual_buy_confirmation_entry(
                trade_date=trade_date, round_num=1, quantity=1, price="1.00",
                mode=pending["mode"], rules=pending, strategy_name=pending["strategy_name"])
            matching_pending = True
        except (KeyError, ValueError):
            pass  # Legacy pending rows may contain only the displayed order terms.
    selected = pending if matching_pending else current_config
    defaults = {field: selected.get(field, current_config.get(field))
                for field in ("buy_threshold", "sell_threshold", "max_hold_days", "strategy_name")}
    defaults["mode"] = (pending.get("mode") if matching_pending else None) or recommendation.get("mode") or "SF"
    defaults["strategy_name"] = defaults.get("strategy_name") or "기본"
    order_day = recommendation.get("buy_order_date") or recommendation.get("order_date")
    return defaults, not matching_pending and (matching_day or trade_date != order_day)


def _manual_buy_confirmation_entry(*, trade_date: str, round_num: int, quantity: int,
                                   price, mode: str, rules: dict, strategy_name: str,
                                   review_required: bool = False, reviewed: bool = False) -> dict:
    """Validate user-supplied lot terms without claiming a brokerage execution."""
    if review_required and reviewed is not True:
        raise ValueError("선택한 체결일의 매수 당시 전략 설정을 확인하고 확인란을 선택해 주세요.")
    invalid = "체결일·회차·수량·가격과 매수 당시 전략 설정을 확인해 주세요."
    try:
        if not isinstance(trade_date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", trade_date):
            raise ValueError
        datetime.strptime(trade_date, "%Y-%m-%d")
        if (type(round_num) is not int or round_num <= 0 or type(quantity) is not int
                or quantity <= 0 or len(str(quantity)) > 19 or mode not in ("SF", "AG")
                or not isinstance(rules, dict)):
            raise ValueError
        limit = Decimal(str(price))
        with localcontext() as context:
            context.prec = 64
            if (isinstance(price, bool) or not limit.is_finite() or limit <= 0
                    or limit != limit.quantize(Decimal("0.01")) or len(format(limit, "f")) > 20):
                raise ValueError
            notional = format(limit * quantity, ".2f")
        thresholds = {}
        for field in ("buy_threshold", "sell_threshold"):
            value = rules[field]
            if isinstance(value, bool) or not math.isfinite(float(value)):
                raise ValueError
            thresholds[field] = float(value)
        hold_days = rules["max_hold_days"]
        if type(hold_days) is not int or hold_days <= 0:
            raise ValueError
        if (not isinstance(strategy_name, str) or not strategy_name.strip() or len(strategy_name) > 120
                or any(ord(character) < 32 for character in strategy_name)):
            raise ValueError
        return {"position_key": f"{round_num}_{trade_date}", "trade_date": trade_date,
                "round": round_num, "quantity": quantity, "price": format(limit, ".2f"),
                "notional": notional, "mode": mode, **thresholds,
                "max_hold_days": hold_days, "strategy_name": strategy_name}
    except (KeyError, TypeError, ValueError, OverflowError, InvalidOperation):
        raise ValueError(invalid) from None


def _apply_manual_buy_confirmation(trader, previous_snapshot: dict, entry: dict) -> tuple:
    """Queue a broker lot mapping; legacy accounts retain their manual fill flow."""
    expected_fields = {"position_key", "trade_date", "round", "quantity", "price", "notional",
                       "mode", "buy_threshold", "sell_threshold", "max_hold_days", "strategy_name"}
    if not isinstance(entry, dict) or set(entry) != expected_fields:
        raise ValueError("수동 매수 확인 정보의 형식을 확인해 주세요.")
    normalized = _manual_buy_confirmation_entry(
        trade_date=entry["trade_date"], round_num=entry["round"], quantity=entry["quantity"],
        price=entry["price"], mode=entry["mode"], rules=entry, strategy_name=entry["strategy_name"])
    if entry["position_key"] != normalized["position_key"] or str(entry["notional"]) != normalized["notional"]:
        raise ValueError("수동 매수 확인 정보의 회차·금액이 일치하지 않습니다.")
    snapshot = deepcopy(previous_snapshot or {})
    key, day = normalized["position_key"], normalized["trade_date"]
    existing = any(pos.get("round") == normalized["round"]
                   and (pos["buy_date"].strftime("%Y-%m-%d") if hasattr(pos["buy_date"], "strftime")
                        else str(pos["buy_date"])) == day for pos in trader.positions)
    if key in snapshot or existing:
        return snapshot, "already_position"
    if "broker_sync" in snapshot:
        sync = snapshot["broker_sync"]
        if (not isinstance(sync, dict) or type(sync.get("version")) is not int or sync["version"] != 1
                or not isinstance(sync.get("executions"), dict)):
            raise ValueError("실제 체결 동기화 기록을 먼저 확인해 주세요.")
        if any(isinstance(row, dict) and row.get("side") == "BUY" and row.get("position_key") == key
               for row in sync["executions"].values()):
            return snapshot, "already_position"
        confirmations = snapshot.get("manual_buy_confirmations", [])
        if not isinstance(confirmations, list):
            raise ValueError("저장된 수동 매수 확인 정보를 먼저 확인해 주세요.")
        for previous in confirmations:
            if not isinstance(previous, dict) or set(previous) != expected_fields:
                raise ValueError("저장된 수동 매수 확인 정보를 먼저 확인해 주세요.")
            if previous.get("position_key") == key or previous.get("trade_date") == day:
                if previous == normalized:
                    return snapshot, "already_confirmation"
                raise ValueError("같은 체결일의 확인 내용이 다릅니다. 저장된 날짜·회차·수량·가격을 확인해 주세요.")
        snapshot["manual_buy_confirmations"] = confirmations + [normalized]
        return snapshot, "mapping_saved"
    amount = float(normalized["notional"])
    if amount > trader.available_cash:
        raise ValueError(f"예수금 부족: 필요 ${amount:,.2f}, 보유 ${trader.available_cash:,.2f}")
    position = {"round": normalized["round"], "buy_date": datetime.strptime(day, "%Y-%m-%d"),
                "buy_price": float(normalized["price"]), "shares": normalized["quantity"],
                "amount": amount, **{field: normalized[field] for field in
                                       ("mode", "buy_threshold", "sell_threshold", "max_hold_days", "strategy_name")}}
    trader.positions.append(position)
    trader.available_cash -= amount
    result = _build_snapshot_from_positions(trader, snapshot, include_runtime_state=True,
                                            preserve_saved_positions=False)
    result.pop("manual_cash_lock", None)
    return result, "position_added"

def _build_snapshot_from_positions(
    trader: SOXLQuantTrader,
    previous_snapshot: dict,
    include_runtime_state: bool = True,
    preserve_saved_positions: bool = True,
) -> dict:
    """트레이더 보유 포지션을 저장용 스냅샷으로 변환. 기존 저장 수량은 우선 보존."""
    if "atr70_r2" in (previous_snapshot or {}):
        return deepcopy(previous_snapshot)
    current_snapshot = {}
    for pos in trader.positions:
        buy_date = pos['buy_date']
        buy_date_str = buy_date.strftime('%Y-%m-%d') if isinstance(buy_date, (datetime, pd.Timestamp)) else str(buy_date)
        snap_key = f"{pos['round']}_{buy_date_str}"
        saved = previous_snapshot.get(snap_key) if previous_snapshot and preserve_saved_positions else None
        if not saved and previous_snapshot and preserve_saved_positions:
            for sk, sv in previous_snapshot.items():
                if sk.endswith(f"_{buy_date_str}"):
                    saved = sv
                    break
        if saved:
            position_payload = {
                'shares': int(saved['shares']),
                'buy_price': float(pos['buy_price']),
                'amount': float(saved['shares']) * float(pos['buy_price']),
                'round': int(pos['round']),
                'mode': str(pos.get('mode') or saved.get('mode') or 'SF'),
            }
            current_snapshot[snap_key] = _preserve_position_strategy_fields(
                position_payload, pos, saved
            )
        else:
            position_payload = {
                'shares': int(pos['shares']),
                'buy_price': float(pos['buy_price']),
                'amount': float(pos['amount']),
                'round': int(pos['round']),
                'mode': str(pos.get('mode') or 'SF'),
            }
            current_snapshot[snap_key] = _preserve_position_strategy_fields(
                position_payload, pos
            )

    # 아직 체결되지 않은 전날 표시 주문은 자동 프리셋 순회 중에도 보존한다.
    # 같은 회차·주문일 포지션이 생겼다면 체결된 것이므로 pending 메타데이터를 제거한다.
    pending_buy = (previous_snapshot or {}).get("pending_buy")
    if isinstance(pending_buy, dict):
        try:
            pending_key = f"{int(pending_buy['round'])}_{pending_buy['order_date']}"
        except Exception:
            pending_key = ""
        if pending_key and pending_key not in current_snapshot:
            current_snapshot["pending_buy"] = dict(pending_buy)
    if include_runtime_state:
        current_snapshot['available_cash'] = float(getattr(trader, 'available_cash', 0.0) or 0.0)
        current_snapshot['processed_seed_dates'] = sorted(list(getattr(trader, 'processed_seed_dates', set()) or []))
        try:
            current_snapshot['as_of_date'] = trader.get_latest_trading_day().strftime("%Y-%m-%d")
        except Exception:
            # Keep a prior exact checkpoint if market-calendar data is temporarily
            # unavailable. Falling back to a wall-clock date could skip trades.
            previous_as_of = str((previous_snapshot or {}).get('as_of_date') or '').strip()
            if previous_as_of:
                current_snapshot['as_of_date'] = previous_as_of
        if not _snapshot_has_positions(current_snapshot):
            try:
                latest_day = trader.get_latest_trading_day().date()
                resume_day = latest_day
                for _ in range(14):
                    resume_day -= timedelta(days=1)
                    if not trader.is_market_closed(datetime(resume_day.year, resume_day.month, resume_day.day)):
                        break
                current_snapshot['cash_snapshot_date'] = resume_day.strftime("%Y-%m-%d")
            except Exception:
                current_snapshot['cash_snapshot_date'] = datetime.now().strftime("%Y-%m-%d")
    if getattr(trader, 'profit_loss_compounding_enabled', False):
        current_snapshot['compound_seed'] = float(getattr(trader, 'compound_seed', 0.0) or 0.0)
        current_snapshot['compound_reference_seed'] = float(getattr(trader, 'compound_reference_seed', 0.0) or 0.0)
        current_snapshot['compound_profit_rate'] = float(getattr(trader, 'profit_compounding_rate', 0.0) or 0.0)
        current_snapshot['compound_loss_rate'] = float(getattr(trader, 'loss_compounding_rate', 0.0) or 0.0)
        compound_settlements = _serialize_compound_settlements(
            list(getattr(trader, 'compound_settlements', []) or [])
        )
        if compound_settlements:
            current_snapshot['compound_settlements'] = compound_settlements
    current_snapshot[MA_ALIGNMENT_SWITCH_KEY] = bool(
        getattr(
            trader,
            MA_ALIGNMENT_SWITCH_KEY,
            (previous_snapshot or {}).get(MA_ALIGNMENT_SWITCH_KEY, False),
        )
    )
    _merge_snapshot_max_mdd(current_snapshot, previous_snapshot or {})
    _preserve_broker_snapshot_metadata(current_snapshot, previous_snapshot or {})
    return current_snapshot

def _pending_buy_from_recommendation(
    trader: SOXLQuantTrader,
    recommendation: dict,
) -> Optional[dict]:
    """Convert the exact displayed buy quantity into persistent pending-order metadata."""
    if not recommendation.get("can_buy"):
        return None
    try:
        round_num = int(recommendation["next_buy_round"])
        target_price = float(recommendation["buy_price"])
        target_amount = float(recommendation["next_buy_amount"])
        basis_date = str(recommendation["basis_date"])
        quantity = int(target_amount / target_price)
        # 화면에 표시한 주문일과 스냅샷에 저장하는 주문일은 반드시 같아야 한다.
        order_date = str(
            recommendation.get("buy_order_date")
            or trader._get_next_trading_day(basis_date)
        )
    except Exception:
        return None
    if round_num <= 0 or target_price <= 0 or quantity <= 0:
        return None
    return {
        "round": round_num,
        "order_date": order_date,
        "quantity": quantity,
        "target_price": target_price,
        "basis_date": basis_date,
    }

def _simulate_preset_snapshot(preset_name: str, preset: dict, previous_snapshot: dict) -> tuple:
    """프리셋 하나를 임시 트레이더로 시뮬레이션하고 저장용 스냅샷을 반환."""
    if not previous_snapshot:
        return None, "기존 스냅샷을 불러오지 못해 자동 갱신을 중단했습니다."
    if preset_name == "KMW2" and (
        preset.get("atr70_r2_mix_enabled", False)
        or "atr70_r2" in previous_snapshot
    ):
        # Enabling the switch is an instruction to wait for confirmed sales,
        # never permission to invent those sales from historical prices.
        return deepcopy(previous_snapshot), None

    temp_trader = SOXLQuantTrader(
        initial_capital=preset['initial_capital'],
        sf_config=st.session_state.get('sf_config'),
        ag_config=st.session_state.get('ag_config'),
        auto_update_rsi=False,
    )
    ma_alignment_enabled = bool(
        preset.get(
            MA_ALIGNMENT_SWITCH_KEY,
            (previous_snapshot or {}).get(MA_ALIGNMENT_SWITCH_KEY, False),
        )
    )
    configure_app_trader(
        temp_trader,
        ma_alignment_enabled=ma_alignment_enabled,
    )
    temp_trader.session_start_date = preset.get('session_start_date')
    temp_trader.set_seed_increases(preset.get('seed_increases') or [])
    if st.session_state.get('test_today_override'):
        temp_trader.set_test_today(st.session_state.test_today_override)
    temp_trader.clear_cache()

    start_date = preset.get('session_start_date')
    effective_snapshot = dict(previous_snapshot or {})
    effective_snapshot[MA_ALIGNMENT_SWITCH_KEY] = ma_alignment_enabled
    sim_result = (temp_trader.restore_real_positions(effective_snapshot)
                  if "broker_sync" in effective_snapshot
                  else temp_trader.simulate_from_snapshot_to_today(effective_snapshot, start_date, quiet=True))
    if sim_result and "error" in sim_result:
        return None, sim_result["error"]

    current_snapshot = _build_snapshot_from_positions(temp_trader, effective_snapshot)
    _, current_price = _calculate_trader_live_mdd_info(
        temp_trader,
        sim_result,
        current_snapshot,
    )
    mdd_info = _calculate_preset_full_history_mdd(preset)
    _record_snapshot_max_mdd(preset_name, current_snapshot, mdd_info, current_price)
    return current_snapshot, None

def auto_save_all_preset_snapshots() -> list:
    """모든 프리셋을 순회해 새 확정 거래일 스냅샷이 있으면 저장."""
    results = []
    for preset_name, preset in get_preset_configs().items():
        try:
            previous_snapshot = load_preset_snapshot(preset_name)
            if not previous_snapshot:
                results.append({
                    "preset": preset_name,
                    "status": "missing_snapshot",
                    "message": "기존 스냅샷을 불러오지 못해 자동 저장을 건너뛰었습니다.",
                })
                continue
            current_snapshot, err = _simulate_preset_snapshot(preset_name, preset, previous_snapshot)
            if err:
                results.append({"preset": preset_name, "status": "error", "message": err})
                continue
            if not _should_auto_save_snapshot(previous_snapshot, current_snapshot):
                results.append({"preset": preset_name, "status": "skipped"})
                continue
            ok, save_err = save_preset_snapshot(preset_name, current_snapshot)
            results.append({
                "preset": preset_name,
                "status": "saved" if ok else "save_error",
                "message": save_err,
                "max_date": _snapshot_max_date(current_snapshot),
            })
        except Exception as e:
            results.append({"preset": preset_name, "status": "error", "message": str(e)})
    return results

def _snapshot_content_key(snapshot: dict) -> str:
    try:
        payload = json.dumps(snapshot or {}, sort_keys=True, default=str, separators=(",", ":"))
    except Exception:
        payload = str(snapshot or {})
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()

def auto_save_all_preset_snapshots_if_needed(current_snapshot: dict, ttl_seconds: int = 300) -> list:
    cache_key = f"{st.session_state.get('active_preset') or ''}:{_snapshot_content_key(current_snapshot)}"
    now_ts = datetime.now().timestamp()
    cached_key = st.session_state.get('_all_preset_snapshot_save_key')
    cached_at = float(st.session_state.get('_all_preset_snapshot_save_at') or 0)
    if cached_key == cache_key and (now_ts - cached_at) < ttl_seconds:
        return st.session_state.get('_all_preset_snapshot_save_result', [])

    result = auto_save_all_preset_snapshots()
    st.session_state._all_preset_snapshot_save_key = cache_key
    st.session_state._all_preset_snapshot_save_at = now_ts
    st.session_state._all_preset_snapshot_save_result = result
    return result

def save_preset_snapshot(preset_name: str, snapshot: dict) -> tuple:
    """특정 프리셋의 스냅샷을 GitHub에 저장. (성공여부, 에러메시지) 반환"""
    if preset_name == "KMW3":
        return False, "삭제된 프리셋입니다."
    all_data, sha = _gh_load_all_snapshots()
    if not isinstance(all_data, dict) or not all_data or not isinstance(sha, str) or not sha:
        return False, "전체 프리셋의 최신 원본과 버전을 확인하지 못해 저장을 중단했습니다. 다시 불러온 뒤 시도해 주세요."
    previous_snapshot = (all_data or {}).get(preset_name, {})
    if not _broker_snapshot_write_allowed(snapshot, previous_snapshot):
        return False, "실제 체결 기록 또는 보유내역 반영일이 맞지 않습니다. 프리셋을 다시 열어 최신 상태를 확인하세요."
    if _is_manual_cash_locked_snapshot(previous_snapshot) and not _snapshot_has_positions(snapshot):
        return True, ""
    if snapshot:
        snapshot = _merge_snapshot_max_mdd(dict(snapshot), previous_snapshot)
    all_data[preset_name] = snapshot
    ok, err = _gh_save_all_snapshots(all_data, sha)
    if not ok and "GitHub API" in str(err) and "(409)" in str(err):
        latest_data, latest_sha = _gh_load_all_snapshots()
        if not isinstance(latest_data, dict) or not latest_data or not isinstance(latest_sha, str) or not latest_sha:
            return False, "전체 프리셋의 최신 원본과 버전을 확인하지 못해 저장을 중단했습니다. 다시 불러온 뒤 시도해 주세요."
        latest_previous = (latest_data or {}).get(preset_name, {})
        if not _broker_snapshot_write_allowed(snapshot, latest_previous):
            return False, "실제 체결 기록 또는 보유내역 반영일이 맞지 않습니다. 프리셋을 다시 열어 최신 상태를 확인하세요."
        if _is_manual_cash_locked_snapshot(latest_previous) and not _snapshot_has_positions(snapshot):
            return True, ""
        if snapshot:
            snapshot = _merge_snapshot_max_mdd(dict(snapshot), latest_previous)
        latest_data[preset_name] = snapshot
        all_data = latest_data
        ok, err = _gh_save_all_snapshots(all_data, latest_sha)
    if ok:
        _, new_sha = _gh_load_all_snapshots()
        st.session_state._gh_snapshot_sha = new_sha
        st.session_state._gh_snapshot_all = all_data
    # GitHub 저장 실패 여부와 무관하게 로컬 스냅샷도 최신화한다.
    # 로컬 파일은 네트워크 실패 시 fallback으로 사용된다.
    try:
        _write_local_all_snapshots(all_data)
        st.session_state._gh_snapshot_all = all_data
    except Exception:
        pass
    return ok, err

def _load_all_snapshots_for_display() -> dict:
    all_data = getattr(st.session_state, "_gh_snapshot_all", None)
    if isinstance(all_data, dict) and all_data:
        return all_data
    all_data, sha = _gh_load_all_snapshots()
    if all_data:
        st.session_state._gh_snapshot_all = all_data
        st.session_state._gh_snapshot_sha = sha
        return all_data
    return _load_all_snapshots_fallback(prefer_local=True)

def _refresh_preset_max_mdds_for_display(all_data: dict, ttl_seconds: int = 300) -> dict:
    now_ts = datetime.now().timestamp()
    cached_at = float(st.session_state.get("_preset_max_mdd_refresh_at") or 0)
    if cached_at and (now_ts - cached_at) < ttl_seconds:
        return all_data or {}

    refreshed = dict(all_data or {})
    results = []
    for preset_name, preset in get_preset_configs().items():
        try:
            previous_snapshot = refreshed.get(preset_name, {})
            if not previous_snapshot:
                results.append({
                    "preset": preset_name,
                    "status": "missing_snapshot",
                    "message": "기존 스냅샷을 불러오지 못해 MDD 자동 갱신을 건너뛰었습니다.",
                })
                continue
            previous_mdd = _snapshot_max_mdd(previous_snapshot)
            current_snapshot, err = _simulate_preset_snapshot(preset_name, preset, previous_snapshot)
            if err or current_snapshot is None:
                results.append({"preset": preset_name, "status": "error", "message": err or "snapshot unavailable"})
                continue

            refreshed[preset_name] = current_snapshot
            current_mdd = _snapshot_max_mdd(current_snapshot)
            if current_mdd != previous_mdd:
                ok, save_err = save_preset_snapshot(preset_name, current_snapshot)
                results.append({
                    "preset": preset_name,
                    "status": "saved" if ok else "save_error",
                    "message": save_err,
                })
            else:
                results.append({"preset": preset_name, "status": "unchanged"})
        except Exception as e:
            results.append({"preset": preset_name, "status": "error", "message": str(e)})

    st.session_state._preset_max_mdd_refresh_at = now_ts
    st.session_state._preset_max_mdd_refresh_result = results
    st.session_state._gh_snapshot_all = refreshed
    return refreshed

def show_preset_max_mdd_summary() -> None:
    all_data = _load_all_snapshots_for_display()
    st.subheader("📉 프리셋별 최고 MDD")
    # 화면/프리셋 버튼 rerun 때마다 5개 계좌를 재시뮬레이션하면 Yahoo 호출이
    # 폭증한다. 저장값을 즉시 표시하고, 무거운 전체 계산은 사용자가 요청할 때만 한다.
    if st.button(
        "🔄 프리셋 MDD 수동 갱신",
        key="refresh_all_preset_mdds",
        help="모든 프리셋의 전체 이력을 다시 계산합니다. 평소에는 저장된 값을 표시합니다.",
        use_container_width=True,
    ):
        with st.spinner("프리셋별 최고 MDD 계산 중..."):
            all_data = _refresh_preset_max_mdds_for_display(all_data, ttl_seconds=0)

    rows = []
    for preset_name in _PRESET_NAMES:
        snapshot = (all_data or {}).get(preset_name, {})
        if st.session_state.get("active_preset") == preset_name and st.session_state.get("positions_snapshot"):
            active_snapshot = dict(st.session_state.positions_snapshot)
            _merge_snapshot_max_mdd(active_snapshot, snapshot)
            st.session_state.positions_snapshot = active_snapshot
            snapshot = active_snapshot
        info = _snapshot_max_mdd(snapshot)
        percent = info.get("percent") if info else None
        price = info.get("soxlPrice") if info else None
        rows.append({
            "프리셋": preset_name,
            "최고 MDD": f"{float(percent):.2f}%" if percent is not None else "-",
            "발생일": info.get("date", "-") if info else "-",
            "SOXL": f"${float(price):.2f}" if price is not None else "-",
            "갱신": info.get("updatedAt", "-") if info else "-",
        })

    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption("저장된 스냅샷 기준입니다. 전체 재계산은 위 수동 갱신 버튼으로 실행합니다.")
    refresh_errors = [
        item for item in st.session_state.get("_preset_max_mdd_refresh_result", [])
        if item.get("status") in ("error", "save_error")
    ]
    if refresh_errors:
        st.caption("일부 프리셋은 계산/저장에 실패해 기존 저장값을 표시했습니다.")

def _copy_seed_increases(seeds: list) -> list:
    """시드증액 목록을 JSON 저장 가능한 형태로 복사."""
    copied = []
    for seed in seeds or []:
        try:
            item = {
                "date": str(seed.get("date", "")),
                "amount": float(seed.get("amount", 0) or 0),
            }
            if seed.get("description"):
                item["description"] = str(seed.get("description"))
            if item["date"]:
                copied.append(item)
        except Exception:
            continue
    return sorted(copied, key=lambda x: x["date"])

def _normalize_preset_config(config: dict) -> dict:
    """프리셋 설정을 저장/복원용으로 정규화."""
    result = {
        "initial_capital": float(config.get("initial_capital", 0) or 0),
        "session_start_date": str(config.get("session_start_date", "")),
        "seed_increases": _copy_seed_increases(config.get("seed_increases") or []),
        "position_edits": dict(config.get("position_edits") or {}),
        MA_ALIGNMENT_SWITCH_KEY: bool(config.get(MA_ALIGNMENT_SWITCH_KEY, False)),
    }
    if "atr70_r2_mix_enabled" in config:
        result["atr70_r2_mix_enabled"] = bool(config["atr70_r2_mix_enabled"])
    for field in ("strategy_id", "strategy_name", "simulation", "execution_mode", "commission_rate"):
        if field in config:
            result[field] = config[field]
    return result

def _preset_state_key(preset_name: str) -> str:
    return f"{preset_name.lower()}_preset"

def load_persisted_preset_configs() -> dict:
    """스냅샷 JSON의 _preset_configs에서 저장된 프리셋 설정 로드."""
    all_data, sha = _gh_load_all_snapshots()
    if all_data:
        st.session_state._gh_snapshot_sha = sha
        st.session_state._gh_snapshot_all = all_data
    else:
        all_data = _load_all_snapshots_fallback(prefer_local=not bool(_gh_headers()))
    configs = all_data.get(_PRESET_CONFIGS_KEY, {})
    return configs if isinstance(configs, dict) else {}

def apply_persisted_preset_configs() -> None:
    """앱 시작 시 저장된 프리셋 설정을 기본값 위에 덮어쓴다."""
    if st.session_state.get("_preset_configs_loaded"):
        return
    persisted = load_persisted_preset_configs()
    if not persisted:
        # Secrets/네트워크가 복구된 뒤 다음 rerun에서 다시 읽는다. 빈 결과를
        # 로드 완료로 고정하면 기본 프리셋 설정으로 전체 재시뮬레이션될 수 있다.
        return
    for preset_name, persisted_config in persisted.items():
        key = _preset_state_key(preset_name)
        if key not in st.session_state or not isinstance(persisted_config, dict):
            continue
        merged = dict(st.session_state[key])
        for field in (
            "initial_capital",
            "session_start_date",
            "seed_increases",
            "position_edits",
            MA_ALIGNMENT_SWITCH_KEY,
            "strategy_id",
            "strategy_name",
            "simulation",
            "execution_mode",
            "commission_rate",
        ):
            if field in persisted_config:
                merged[field] = persisted_config[field]
        if preset_name == "KMW2":
            merged["atr70_r2_mix_enabled"] = bool(persisted_config.get("atr70_r2_mix_enabled", False))
        st.session_state[key] = _normalize_preset_config(merged)
    st.session_state._preset_configs_loaded = True

def ensure_preset_seed_increase(preset_name: str, date: str, amount: float) -> None:
    """특정 프리셋에 반드시 있어야 하는 시드증액을 현재 세션에도 반영."""
    key = _preset_state_key(preset_name)
    if key not in st.session_state:
        return

    def has_seed(seeds: list) -> bool:
        return any(
            str(seed.get("date")) == date and float(seed.get("amount", 0) or 0) == float(amount)
            for seed in seeds or []
        )

    preset = dict(st.session_state[key])
    seeds = _copy_seed_increases(preset.get("seed_increases") or [])
    if not has_seed(seeds):
        seeds.append({"date": date, "amount": float(amount)})
        preset["seed_increases"] = _copy_seed_increases(seeds)
        st.session_state[key] = _normalize_preset_config(preset)

    if st.session_state.get("active_preset") == preset_name and "seed_increases" in st.session_state:
        active_seeds = _copy_seed_increases(st.session_state.seed_increases)
        if not has_seed(active_seeds):
            active_seeds.append({"date": date, "amount": float(amount)})
            st.session_state.seed_increases = _copy_seed_increases(active_seeds)

def sync_active_preset_config_from_session() -> None:
    """현재 UI의 투자 설정/시드증액을 활성 프리셋 dict에 반영."""
    preset_name = st.session_state.get("active_preset")
    if not preset_name:
        return
    key = _preset_state_key(preset_name)
    if key not in st.session_state:
        return
    preset = dict(st.session_state[key])
    preset["initial_capital"] = float(st.session_state.get("initial_capital", preset.get("initial_capital", 0)) or 0)
    preset["session_start_date"] = str(st.session_state.get("session_start_date", preset.get("session_start_date", "")))
    preset["seed_increases"] = _copy_seed_increases(st.session_state.get("seed_increases") or [])
    if "position_edits" in st.session_state:
        preset["position_edits"] = dict(st.session_state.position_edits or {})
    preset[MA_ALIGNMENT_SWITCH_KEY] = bool(
        st.session_state.get(MA_ALIGNMENT_SWITCH_KEY, False)
    )
    if preset_name == "KMW2":
        preset["atr70_r2_mix_enabled"] = bool(
            st.session_state.get("atr70_r2_mix_enabled", preset.get("atr70_r2_mix_enabled", False))
        )
    st.session_state[key] = _normalize_preset_config(preset)

def save_active_preset_config() -> tuple:
    """활성 프리셋 설정을 스냅샷 JSON의 _preset_configs에 저장."""
    preset_name = st.session_state.get("active_preset")
    if not preset_name:
        return True, ""
    sync_active_preset_config_from_session()
    key = _preset_state_key(preset_name)
    if key not in st.session_state:
        return False, f"알 수 없는 프리셋입니다: {preset_name}"

    all_data, sha = _gh_load_all_snapshots()
    if not all_data:
        all_data = (
            getattr(st.session_state, "_gh_snapshot_all", None)
            or _load_all_snapshots_fallback(prefer_local=not bool(_gh_headers()))
        )
        sha = getattr(st.session_state, "_gh_snapshot_sha", None)

    configs = all_data.get(_PRESET_CONFIGS_KEY, {})
    if not isinstance(configs, dict):
        configs = {}
    selected_config = _normalize_preset_config(st.session_state[key])
    if preset_name == "KMW2" and isinstance(configs.get(preset_name), dict):
        # Seed/settings saves must not undo a mixed switch changed in another
        # browser. Only save_preset_atr70_r2_setting changes this preference.
        selected_config["atr70_r2_mix_enabled"] = bool(configs[preset_name].get("atr70_r2_mix_enabled", False))
        st.session_state[key]["atr70_r2_mix_enabled"] = selected_config["atr70_r2_mix_enabled"]
        st.session_state["atr70_r2_mix_enabled"] = selected_config["atr70_r2_mix_enabled"]
    configs[preset_name] = selected_config
    all_data[_PRESET_CONFIGS_KEY] = configs

    ok, err = _gh_save_all_snapshots(all_data, sha)
    if ok:
        _, new_sha = _gh_load_all_snapshots()
        st.session_state._gh_snapshot_sha = new_sha
    st.session_state._gh_snapshot_all = all_data
    try:
        _write_local_all_snapshots(all_data)
    except Exception:
        pass
    st.session_state._preset_config_save_result = (ok, err)
    return ok, err

def save_preset_ma_alignment_setting(preset_name: str, enabled: bool) -> tuple:
    """Reject stale pages trying to change the retired standalone strategy."""
    return False, "기존 정배열 스위치는 종료되었습니다. KMW2의 반반매매 (ATR70-R2) 스위치를 사용해 주세요."


def save_preset_atr70_r2_setting(preset_name: str, enabled: bool) -> tuple:
    """Save only the KMW2 preference; never start a strategy or alter its ledger."""
    if preset_name != "KMW2" or "kmw2_preset" not in st.session_state:
        return False, "반반매매 (ATR70-R2)는 KMW2에서만 사용할 수 있습니다."
    enabled = bool(enabled)
    all_data, sha = _gh_load_all_snapshots()
    if not all_data:
        all_data = deepcopy(st.session_state.get("_gh_snapshot_all") or {})
        sha = st.session_state.get("_gh_snapshot_sha")
    if not isinstance(all_data, dict) or not all_data:
        return False, "저장된 계좌 정보를 확인하지 못했습니다. 최신 프리셋을 다시 불러와 주세요."

    def apply_setting(data):
        updated = deepcopy(data)
        configs = updated.get(_PRESET_CONFIGS_KEY, {})
        configs = dict(configs) if isinstance(configs, dict) else {}
        current = configs.get("KMW2", {})
        current = dict(current) if isinstance(current, dict) else {}
        if not current:
            current = _normalize_preset_config(st.session_state.kmw2_preset)
        current["atr70_r2_mix_enabled"] = enabled
        configs["KMW2"] = current
        updated[_PRESET_CONFIGS_KEY] = configs
        snapshot = updated.get("KMW2")
        if isinstance(snapshot, dict) and snapshot:
            snapshot["atr70_r2_mix_enabled"] = enabled
        return updated

    updated = apply_setting(all_data)
    ok, err = _gh_save_all_snapshots(updated, sha)
    if not ok and "GitHub API" in str(err) and "(409)" in str(err):
        latest, latest_sha = _gh_load_all_snapshots()
        if not isinstance(latest, dict) or not latest:
            return False, "동시에 변경된 최신 계좌 정보를 확인하지 못해 설정을 저장하지 않았습니다."
        updated = apply_setting(latest)
        ok, err = _gh_save_all_snapshots(updated, latest_sha)
    if not ok:
        # A failed preference write cannot look enabled locally while the live
        # engine continues trading the old configuration.
        return False, str(err)

    saved_config = _normalize_preset_config(updated[_PRESET_CONFIGS_KEY]["KMW2"])
    st.session_state.kmw2_preset = saved_config
    st.session_state["atr70_r2_mix_enabled"] = enabled
    st.session_state._gh_snapshot_all = updated
    _, new_sha = _gh_load_all_snapshots()
    st.session_state._gh_snapshot_sha = new_sha
    if st.session_state.get("active_preset") == "KMW2":
        # Use the latest server snapshot rather than a stale open page's lots.
        st.session_state.positions_snapshot = deepcopy(updated.get("KMW2") or {})
    try:
        _write_local_all_snapshots(updated)
    except Exception:
        pass
    return True, ""


def _atr70_r2_ui_selected(snapshot=None) -> bool:
    if st.session_state.get("active_preset") != "KMW2":
        return False
    preset = st.session_state.get("kmw2_preset") or {}
    if snapshot is None:
        snapshot = st.session_state.get("positions_snapshot") or {}
    return bool(preset.get("atr70_r2_mix_enabled", False) or "atr70_r2" in snapshot)


def _atr70_r2_live_start(snapshot):
    """Read the confirmed mixed ledger's starting capital and session."""
    state = snapshot.get(ATR70_R2_STATE_KEY) if isinstance(snapshot, dict) else None
    if not isinstance(state, dict) or state.get("phase") != "ACTIVE":
        return None
    try:
        started = state["activated_session"]
        if datetime.strptime(started, "%Y-%m-%d").strftime("%Y-%m-%d") != started:
            return None
        if isinstance(state["initial_cash"], bool):
            return None
        capital = Decimal(str(state["initial_cash"]))
        if not capital.is_finite() or capital <= 0:
            return None
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None
    return float(capital), started


def _atr70_r2_waiting_message(snapshot):
    legacy_held = any(
        re.fullmatch(r"[1-9][0-9]*_\d{4}-\d{2}-\d{2}", key)
        and isinstance(lot, dict) and lot.get("shares", 0)
        for key, lot in snapshot.items()
    )
    if legacy_held:
        return "기존 보유분 전량 매도 대기 · 신규 매수 중단"
    return "실계좌 시작 조건 확인 대기 · 신규 매수 중단"


def _snapshot_position_keys(snapshot: dict) -> list:
    keys = []
    for key, value in (snapshot or {}).items():
        if not isinstance(value, dict) or "_" not in str(key):
            continue
        try:
            _, date_text = str(key).split("_", 1)
            datetime.strptime(date_text, "%Y-%m-%d")
        except Exception:
            continue
        keys.append(key)
    return keys

def _adjust_snapshot_for_seed_change(snapshot: dict, seed: dict, action: str) -> dict:
    adjusted = dict(snapshot or {})
    if not adjusted:
        return adjusted

    try:
        amount = float(seed.get("amount", 0) or 0)
    except Exception:
        amount = 0.0
    seed_date = str(seed.get("date", "")).strip()
    if not seed_date or amount == 0:
        return adjusted

    processed = [str(value) for value in adjusted.get("processed_seed_dates", []) or []]
    processed_set = set(processed)

    if action == "delete" and seed_date in processed_set:
        if adjusted.get("available_cash") is not None:
            adjusted["available_cash"] = float(adjusted.get("available_cash") or 0.0) - amount
        remaining_same_date = any(str(item.get("date")) == seed_date for item in st.session_state.get("seed_increases", []) or [])
        if not remaining_same_date:
            processed = [value for value in processed if value != seed_date]
    elif action == "add":
        try:
            seed_dt = datetime.strptime(seed_date, "%Y-%m-%d").date()
        except Exception:
            seed_dt = None
        if seed_dt is not None and seed_dt <= datetime.now().date() and seed_date not in processed_set:
            if adjusted.get("available_cash") is not None:
                adjusted["available_cash"] = float(adjusted.get("available_cash") or 0.0) + amount
                processed.append(seed_date)

    if processed:
        adjusted["processed_seed_dates"] = sorted(set(processed))
    else:
        adjusted.pop("processed_seed_dates", None)

    for key in (
        "compound_seed",
        "compound_reference_seed",
        "compound_profit_rate",
        "compound_loss_rate",
        "compound_settlements",
    ):
        adjusted.pop(key, None)

    if adjusted.get("available_cash") is not None and not _snapshot_position_keys(adjusted):
        adjusted["manual_cash_lock"] = True
        adjusted.setdefault("cash_snapshot_date", datetime.now().strftime("%Y-%m-%d"))

    return adjusted

def sync_active_preset_snapshot_after_seed_change(seed: dict, action: str) -> tuple:
    preset_name = st.session_state.get("active_preset")
    if not preset_name:
        st.session_state.positions_snapshot = {}
        return True, ""

    current_snapshot = load_preset_snapshot(preset_name)
    adjusted_snapshot = _adjust_snapshot_for_seed_change(current_snapshot, seed, action)
    st.session_state.positions_snapshot = adjusted_snapshot
    return save_preset_snapshot(preset_name, adjusted_snapshot)


def apply_seed_increase(seed: dict) -> None:
    """확인된 시드증액/인출을 세션, 프리셋 설정, 스냅샷에 반영."""
    seed_increase = {
        "date": str(seed.get("date", "")),
        "amount": float(seed.get("amount", 0) or 0),
    }
    seeds = list(st.session_state.get("seed_increases") or [])
    st.session_state.seed_increases = _copy_seed_increases([*seeds, seed_increase])

    if st.session_state.get("active_preset"):
        sync_active_preset_config_from_session()
        st.session_state._preset_config_save_result = save_active_preset_config()
        sync_active_preset_snapshot_after_seed_change(seed_increase, "add")
    else:
        st.session_state.positions_snapshot = {}

    st.session_state.trader = None
    amount = seed_increase["amount"]
    if amount > 0:
        st.session_state._seed_increase_feedback = (
            "success",
            f"✅ 시드증액이 추가되었습니다: {seed_increase['date']} - ${amount:,.0f}",
        )
    else:
        st.session_state._seed_increase_feedback = (
            "warning",
            f"⚠️ 시드인출이 추가되었습니다: {seed_increase['date']} - ${abs(amount):,.0f}",
        )


@st.dialog("시드증액/인출 적용 확인")
def confirm_seed_increase(seed: dict) -> None:
    """입력한 시드 변경을 실제 반영하기 전에 사용자 확인을 받음."""
    seed_date = str(seed.get("date", ""))
    amount = float(seed.get("amount", 0) or 0)
    action_label = "시드증액" if amount > 0 else "시드인출"
    signed_amount = f"+${amount:,.0f}" if amount > 0 else f"-${abs(amount):,.0f}"

    st.write(f"다음 {action_label}을 적용할까요?")
    st.markdown(f"**날짜:** {seed_date}  \n**금액:** {signed_amount}")
    st.caption("적용하면 현재 프리셋 설정과 투자 스냅샷에 즉시 반영됩니다.")

    cancel_col, confirm_col = st.columns(2)
    with cancel_col:
        if st.button("취소", use_container_width=True):
            st.rerun()
    with confirm_col:
        if st.button("적용", type="primary", use_container_width=True):
            apply_seed_increase(seed)
            st.rerun()


def delete_seed_increase(seed_index: int) -> None:
    seeds = list(st.session_state.get("seed_increases") or [])
    if not 0 <= seed_index < len(seeds):
        return

    removed_seed = seeds.pop(seed_index)
    st.session_state.seed_increases = _copy_seed_increases(seeds)
    if st.session_state.get("active_preset"):
        sync_active_preset_config_from_session()
        st.session_state._preset_config_save_result = save_active_preset_config()
        sync_active_preset_snapshot_after_seed_change(removed_seed, "delete")
    else:
        st.session_state.positions_snapshot = {}
    st.session_state.trader = None


def render_seed_entry(seed: dict, index: int) -> None:
    amount = float(seed.get("amount", 0) or 0)
    date_text = html.escape(str(seed.get("date", "")))
    if amount >= 0:
        amount_text = f"+${amount:,.0f}"
        amount_class = "positive"
        amount_icon = "💰"
    else:
        amount_text = f"-${abs(amount):,.0f}"
        amount_class = "negative"
        amount_icon = "💸"

    st.markdown(
        f'<div class="seed-entry-date">📅 {date_text}</div>',
        unsafe_allow_html=True,
    )
    try:
        amount_row = st.container(horizontal=True, vertical_alignment="center", gap="small")
    except TypeError:
        amount_row = st.container()

    with amount_row:
        st.markdown(
            f'<span class="seed-entry-amount {amount_class}">{amount_icon} {html.escape(amount_text)}</span>',
            unsafe_allow_html=True,
        )
        st.button(
            "🗑",
            key=f"delete_seed_{index}_{seed.get('date', '')}_{amount}",
            help="시드증액/인출 삭제",
            on_click=delete_seed_increase,
            args=(index,),
            use_container_width=False,
        )


def _deduplicate_positions_by_date(trader, snapshot: dict) -> None:
    """같은 매수일에 여러 포지션이 있으면 하나만 유지 (하루 1매수 원칙). 스냅샷에 있으면 그 값 사용."""
    if "broker_sync" in (snapshot or {}):
        return
    from collections import defaultdict
    by_date = defaultdict(list)
    for idx, pos in enumerate(trader.positions):
        buy_date = pos.get('buy_date')
        if buy_date is None:
            continue
        date_str = buy_date.strftime('%Y-%m-%d') if hasattr(buy_date, 'strftime') else str(buy_date)
        by_date[date_str].append((idx, pos))
    
    to_remove = []
    for date_str, group in by_date.items():
        if len(group) <= 1:
            continue
        group.sort(key=lambda x: x[1]['round'])
        keep_idx, keep_pos = group[0]
        snap_key = f"{keep_pos['round']}_{date_str}"
        saved = snapshot.get(snap_key)
        if not saved:
            for sk, sv in snapshot.items():
                if sk.endswith(f"_{date_str}"):
                    saved = sv
                    break
        if saved:
            keep_pos['shares'] = int(saved['shares'])
            keep_pos['buy_price'] = float(saved['buy_price'])
            keep_pos['amount'] = keep_pos['shares'] * keep_pos['buy_price']
            if 'round' in saved:
                keep_pos['round'] = int(saved['round'])
        for idx, _ in group[1:]:
            to_remove.append(idx)
    
    for idx in sorted(to_remove, reverse=True):
        trader.positions.pop(idx)

def _build_portfolio_mdd_records(
    sim_result: dict,
    portfolio: dict,
    snapshot: dict,
    current_date: str,
    positions: list = None,
) -> list:
    """Build MDD records without inventing a historical peak from current cost basis."""
    records = []

    if isinstance(sim_result, dict):
        for record in sim_result.get("daily_records", []) or []:
            if isinstance(record, dict) and "total_assets" in record:
                records.append(record)

    current_assets = float(portfolio.get("total_portfolio_value", 0.0) or 0.0)
    if current_assets > 0:
        records.append({
            "date": current_date or datetime.now().strftime("%Y-%m-%d"),
            "total_assets": current_assets,
            "source": "current_portfolio",
        })

    return records

def _restore_snapshot_cash_when_positions_unchanged(trader, snapshot: dict) -> bool:
    """Keep a persisted cash balance immutable during read-only recommendation work."""
    if not isinstance(snapshot, dict) or snapshot.get('available_cash') is None:
        return False

    snapshot_positions = {}
    for key, item in _snapshot_position_items(snapshot):
        snapshot_positions[key] = (
            int(item.get('shares', 0) or 0),
            round(float(item.get('buy_price', 0.0) or 0.0), 8),
        )

    runtime_positions = {}
    for pos in getattr(trader, 'positions', []) or []:
        buy_date = pos.get('buy_date')
        date_text = buy_date.strftime('%Y-%m-%d') if hasattr(buy_date, 'strftime') else str(buy_date)
        key = f"{int(pos.get('round', 0) or 0)}_{date_text}"
        runtime_positions[key] = (
            int(pos.get('shares', 0) or 0),
            round(float(pos.get('buy_price', 0.0) or 0.0), 8),
        )

    if runtime_positions != snapshot_positions:
        return False
    trader.available_cash = float(snapshot.get('available_cash') or 0.0)
    return True

def _sync_recommendation_portfolio_cash(recommendation: dict, trader) -> None:
    """Keep displayed totals aligned after restoring read-only snapshot cash."""
    portfolio = (recommendation or {}).get('portfolio')
    if not isinstance(portfolio, dict):
        return
    cash = float(getattr(trader, 'available_cash', 0.0) or 0.0)
    position_value = float(portfolio.get('total_position_value', 0.0) or 0.0)
    portfolio['available_cash'] = cash
    portfolio['total_portfolio_value'] = cash + position_value

# 이전 KMW3 화면을 열어 둔 세션은 프리셋 선택 전 상태로 돌아간다.
if st.session_state.get("active_preset") == "KMW3":
    for key in ("active_preset", "initial_capital", "session_start_date", "seed_increases",
                "position_edits", "positions_snapshot", "trader", "active_tab",
                MA_ALIGNMENT_SWITCH_KEY, ATR70_R2_SWITCH_KEY):
        st.session_state.pop(key, None)
for retired_key in ("kmw3_preset", "_kmw3_last_verified_snapshot", "kmw3_refresh"):
    st.session_state.pop(retired_key, None)
if isinstance(st.session_state.get("_gh_snapshot_all"), dict):
    st.session_state._gh_snapshot_all = _without_kmw3(st.session_state._gh_snapshot_all)

# 세션 상태 초기화
if 'trader' not in st.session_state:
    st.session_state.trader = None
if 'initial_capital' not in st.session_state:
    st.session_state.initial_capital = 9000
if 'session_start_date' not in st.session_state:
    st.session_state.session_start_date = "2025-08-27"  # 기본값 설정
if 'test_today_override' not in st.session_state:
    st.session_state.test_today_override = None
else:
    auto_override = st.session_state.get('_test_today_override_auto_value')
    if auto_override and st.session_state.test_today_override == auto_override:
        st.session_state.test_today_override = None
if '_test_today_override_auto_value' in st.session_state:
    del st.session_state['_test_today_override_auto_value']
if 'authenticated' not in st.session_state:
    st.session_state.authenticated = False
if 'position_edits' not in st.session_state:
    st.session_state.position_edits = {}  # {position_index: {'shares': int, 'buy_price': float}}
if 'positions_snapshot' not in st.session_state:
    st.session_state.positions_snapshot = {}
if 'sf_config' not in st.session_state:
    st.session_state.sf_config = {
        "buy_threshold": 3.5,
        "sell_threshold": 1.1,
        "max_hold_days": 35,
        "split_count": 7,
        "split_ratios": [0.049, 0.127, 0.230, 0.257, 0.028, 0.169, 0.140]
    }
if 'ag_config' not in st.session_state:
    st.session_state.ag_config = {
        "buy_threshold": 3.6,
        "sell_threshold": 3.5,
        "max_hold_days": 7,
        "split_count": 8,
        "split_ratios": [0.062, 0.134, 0.118, 0.148, 0.150, 0.182, 0.186, 0.020]
    }
if 'active_preset' not in st.session_state:
    st.session_state.active_preset = None
if MA_ALIGNMENT_SWITCH_KEY not in st.session_state:
    st.session_state[MA_ALIGNMENT_SWITCH_KEY] = False
if ATR70_R2_SWITCH_KEY not in st.session_state:
    st.session_state[ATR70_R2_SWITCH_KEY] = False
if 'kmw_preset' not in st.session_state:
    st.session_state.kmw_preset = {
        'initial_capital': 9000.0,
        'session_start_date': "2025-08-27",
        'seed_increases': [
            {"date": "2025-10-21", "amount": 31000.0},
            {"date": "2026-06-21", "amount": 11293.0},
        ],
        'position_edits': {},  # 포지션 수정 정보 저장
        MA_ALIGNMENT_SWITCH_KEY: False,
    }
if 'jeh_preset' not in st.session_state:
    st.session_state.jeh_preset = {
        'initial_capital': 2793.0,
        'session_start_date': "2025-10-30",
        'seed_increases': [
            {"date": "2025-12-22", "amount": 13499.0},
            {"date": "2026-01-15", "amount": 2035.0}
        ],
        'position_edits': {},  # 포지션 수정 정보 저장
        MA_ALIGNMENT_SWITCH_KEY: False,
    }
if 'jeh2_preset' not in st.session_state:
    st.session_state.jeh2_preset = {
        'initial_capital': 2704.0,
        'session_start_date': "2025-12-22",
        'seed_increases': [
            {"date": "2026-01-15", "amount": 678.0},
            {"date": "2026-06-16", "amount": 600.0}
        ],
        'position_edits': {},  # 포지션 수정 정보 저장
        MA_ALIGNMENT_SWITCH_KEY: False,
    }
if 'kmw2_preset' not in st.session_state:
    st.session_state.kmw2_preset = {
        'initial_capital': 67612.0,
        'session_start_date': "2026-04-29",
        'seed_increases': [],
        'position_edits': {},
        MA_ALIGNMENT_SWITCH_KEY: False,
        ATR70_R2_SWITCH_KEY: False,
    }
if 'khw_preset' not in st.session_state:
    st.session_state.khw_preset = {
        'initial_capital': 21199.0,
        'session_start_date': "2026-08-17",
        'seed_increases': [],
        'position_edits': {},
        MA_ALIGNMENT_SWITCH_KEY: False,
    }

apply_persisted_preset_configs()
ensure_preset_seed_increase("KMW", "2026-06-21", 11293.0)
ensure_preset_seed_increase("JEH2", "2026-06-16", 600.0)

def login_page():
    """로그인 페이지 - 모바일 최적화"""
    # 간단한 헤더
    st.markdown("# 🔐 MOSxMOS 퀀트투자 시스템")
    st.markdown("### 로그인하여 시스템에 접속하세요")
    
    with st.form("login_form"):
        st.markdown("### 🔑 로그인")
        
        username = st.text_input("사용자 ID", placeholder="사용자 ID를 입력하세요")
        password = st.text_input("비밀번호", type="password", placeholder="비밀번호를 입력하세요")
        
        submitted = st.form_submit_button("로그인", use_container_width=True)
        
        if submitted:
            if username == "mosmos" and password == "mosmos!":
                st.session_state.authenticated = True
                st.success("✅ 로그인 성공!")
                st.rerun()
            else:
                st.error("❌ 잘못된 사용자 ID 또는 비밀번호입니다.")
    

def initialize_trader():
    """트레이더 초기화 - 오류 처리 강화"""
    try:
        _upgrade_session_trader()
    except Exception:
        st.session_state.trader = None
        st.error("계산 기능을 갱신하지 못했습니다. 페이지를 새로고침해 다시 시도해주세요.")
        return
    if st.session_state.trader is None:
        try:
            with st.spinner('MOS 퀀트투자 시스템 초기화 중...'):
                # 사용자 지정 파라미터 가져오기 (없으면 None = 기본값 사용)
                sf_config = st.session_state.get('sf_config')
                ag_config = st.session_state.get('ag_config')
                
                st.session_state.trader = SOXLQuantTrader(
                    initial_capital=st.session_state.initial_capital,
                    sf_config=sf_config,
                    ag_config=ag_config,
                    auto_update_rsi=False,
                )
                configure_app_trader(
                    st.session_state.trader,
                    ma_alignment_enabled=bool(
                        st.session_state.get(MA_ALIGNMENT_SWITCH_KEY, False)
                    ),
                )
                if st.session_state.test_today_override:
                    st.session_state.trader.set_test_today(st.session_state.test_today_override)
                
                # 시드증액은 아래 set_seed_increases로 매 호출 동기화
                
                # 프리셋마다 Trader가 다시 만들어져도 15년 QQQ 갱신은 세션 단위로
                # 제한한다. 성공 시 12시간, 실패 시 10분 뒤에만 다시 시도한다.
                now_ts = datetime.now().timestamp()
                next_check_at = float(st.session_state.get('_rsi_reference_next_check_at') or 0)
                if now_ts >= next_check_at:
                    refresh_ok = False
                    try:
                        refresh_ok = st.session_state.trader.check_and_update_rsi_data()
                        if not refresh_ok:
                            with st.spinner('RSI 참조 데이터 업데이트 중...'):
                                refresh_ok = st.session_state.trader.update_rsi_reference_file()
                                if refresh_ok:
                                    st.success("✅ RSI 참조 데이터가 최신 상태로 업데이트되었습니다.")
                                else:
                                    st.warning("⚠️ RSI 참조 데이터 업데이트에 실패했습니다. 기존 데이터를 사용합니다.")
                    except Exception as e:
                        # RSI 업데이트 실패해도 백테스트/추천은 기존 참조값으로 계속한다.
                        st.warning(f"⚠️ RSI 데이터 확인 중 오류 발생 (기존 데이터 사용): {str(e)[:100]}")
                    cooldown = 12 * 60 * 60 if refresh_ok else 10 * 60
                    st.session_state._rsi_reference_next_check_at = now_ts + cooldown
        except Exception as e:
            st.error(f"시스템 초기화 실패: {str(e)}")
            st.info("페이지를 새로고침해주세요.")
            if st.button("🔄 새로고침"):
                st.rerun()
    # 트레이더 재생성 없이 세션에서 시드만 바뀐 경우에도 시뮬에 반영
    if st.session_state.trader is not None:
        try:
            st.session_state.trader.set_seed_increases(st.session_state.get("seed_increases") or [])
        except Exception:
            pass

def show_atr70_r2_preference_control():
    """Arm the KMW2 transition without changing existing position rules."""
    if st.session_state.get("active_preset") != "KMW2":
        return
    preset = st.session_state.get("kmw2_preset") or {}
    snapshot = st.session_state.get("positions_snapshot") or {}
    enabled = bool(preset.get(ATR70_R2_SWITCH_KEY, False))
    st.session_state[ATR70_R2_SWITCH_KEY] = enabled
    st.subheader("🔀 반반매매 (ATR70-R2) · KMW2")
    feedback = st.session_state.pop("_atr70_r2_save_feedback", None)
    if feedback:
        (st.success if feedback[0] else st.error)(feedback[1])
    toggle_key = "atr70_r2_opt_in_kmw2"

    def save_selected_setting():
        selected = bool(st.session_state[toggle_key])
        ok, err = save_preset_atr70_r2_setting("KMW2", selected)
        if ok:
            message = "KMW2 반반매매 전환을 예약했습니다. 기존 동파 보유분 정리 전에는 혼합 신규 매수를 시작하지 않습니다." if selected else "기본 동파매매를 선택했습니다. 기존 반반매매 보유분은 원래 규칙으로 관리하고 예약금을 뺀 현금부터 동파에 배정합니다."
            st.session_state.trader = None
        else:
            st.session_state[toggle_key] = bool(
                (st.session_state.get("kmw2_preset") or {}).get(ATR70_R2_SWITCH_KEY, False)
            )
            message = f"설정을 저장하지 못해 기존 선택을 유지합니다: {err}"
        st.session_state._atr70_r2_save_feedback = (ok, message)

    # A remote change is display synchronization, not a request to write the
    # widget's previous value back. Streamlit runs on_change before this render.
    st.session_state[toggle_key] = enabled
    st.toggle(
        "반반매매 (ATR70-R2) 적용",
        key=toggle_key,
        on_change=save_selected_setting,
        help="ON은 반반매매, OFF는 기본 동파매매입니다. OFF에서는 기존 ATR70·R2 보유분의 매도 규칙을 유지하고 예약금을 뺀 현금부터 동파를 운용합니다. 다시 ON이면 기존 동파 보유분 정리 후 반반매매를 재개합니다. 엔진 활성화는 별도입니다.",
    )
    st.caption("ATR70 50% + 정배열 R2 50% · 월초 비중조정 · KMW2 전용")
    mixed_state = snapshot.get("atr70_r2")
    if not enabled:
        if "atr70_r2" in snapshot:
            st.info("기본 동파매매 선택 · 기존 반반매매 보유분 청산 관리 유지 · 예약금을 제외한 현금부터 동파에 배정합니다.")
        else:
            st.info("기본 동파매매 적용 중입니다. ON으로 바꾸면 기존 보유분 정리 후 반반매매로 전환합니다.")
    elif isinstance(mixed_state, dict) and mixed_state.get("phase") == "WAITING_FLAT":
        st.warning(_atr70_r2_waiting_message(snapshot))
        st.caption("실제 SOXL 잔고 0주·미체결 및 활성 예약 없음·USD 예수금과 추정 예수금 일치를 확인한 뒤 시작합니다.")
    elif "atr70_r2" in snapshot:
        st.info("혼합 전략 관리 중입니다. ATR 돌파 매수와 익일 시가 청산, R2 종가 주문을 각 전략의 자금으로 관리합니다.")
    elif enabled:
        st.warning(_atr70_r2_waiting_message(snapshot))
        st.caption("실제 SOXL 잔고 0주·미체결 및 활성 예약 없음·USD 예수금과 추정 예수금 일치를 확인한 뒤 시작합니다.")
    else:
        st.caption("스위치를 켜면 기존 보유분 매도를 기다립니다. 자동매매 엔진의 활성화 상태는 별도로 유지됩니다.")




def show_mobile_settings():
    """모바일용 설정 패널"""
    st.markdown("""
    <div class="mobile-settings-panel">
    """, unsafe_allow_html=True)
    
    display_capital = st.session_state.initial_capital
    display_start = st.session_state.session_start_date
    live_start = None
    if st.session_state.get("active_preset") == "KMW2" and _atr70_r2_ui_selected():
        preset = st.session_state.get("kmw2_preset") or {}
        display_capital = preset.get("initial_capital", display_capital)
        display_start = preset.get("session_start_date", display_start)
        live_start = _atr70_r2_live_start(st.session_state.get("positions_snapshot"))
        if live_start:
            display_capital, display_start = live_start
    settings_readonly = _atr70_r2_ui_selected()

    # 투자원금 설정
    initial_capital = st.number_input(
        "💰 초기 투자금 (달러)",
        min_value=1000.0,
        max_value=1000000.0,
        value=float(display_capital),
        step=1000.0,
        format="%.2f" if _atr70_r2_ui_selected() else "%.0f",
        disabled=settings_readonly,
    )
    
    if not settings_readonly and initial_capital != st.session_state.initial_capital:
        st.session_state.initial_capital = initial_capital
        st.session_state.positions_snapshot = {}
        if st.session_state.get('active_preset'):
            save_preset_snapshot(st.session_state.active_preset, {})
        st.session_state.trader = None  # 트레이더 재초기화
        if st.session_state.trader:
            st.session_state.trader.clear_cache()  # 캐시 초기화
        st.rerun()  # 즉시 새로고침
    
    # 시작일 설정
    # session_state에 값이 있으면 사용, 없으면 기본값
    default_start_date = datetime.strptime(display_start, '%Y-%m-%d') if display_start else datetime(2025, 8, 27)
    
    # 날짜 입력
    session_start_date = st.date_input(
        "📅 투자 시작일",
        value=default_start_date,
        max_value=datetime.now(),
        disabled=settings_readonly,
    )
    
    # 프리셋별 투자 설정과 전략을 함께 불러온다.
    pr_col1, pr_col2, pr_col3, pr_col4, pr_col5 = st.columns(5)
    with pr_col1:
        if st.button("KMW", help="초기설정: 9000달러, 시작일 2025/08/27, 2025/10/21 +31,000, 2026/06/21 +11,293", use_container_width=True):
            kmw = st.session_state.kmw_preset
            st.session_state.initial_capital = kmw['initial_capital']
            st.session_state.session_start_date = kmw['session_start_date']
            st.session_state.seed_increases = _copy_seed_increases(kmw['seed_increases'])
            if 'position_edits' in kmw and kmw['position_edits']:
                st.session_state.position_edits = kmw['position_edits'].copy()
            else:
                st.session_state.position_edits = {}
            st.session_state.active_preset = "KMW"
            st.session_state[MA_ALIGNMENT_SWITCH_KEY] = bool(
                kmw.get(MA_ALIGNMENT_SWITCH_KEY, False)
            )
            st.session_state.positions_snapshot = load_preset_snapshot("KMW")
            st.session_state.trader = None
            st.rerun()
    with pr_col2:
        if st.button("JEH", help="초기설정: 2793달러, 시작일 2025/10/30, 2025/12/22 +13,499, 2026/01/15 +2,035", use_container_width=True):
            jeh = st.session_state.jeh_preset
            st.session_state.initial_capital = jeh['initial_capital']
            st.session_state.session_start_date = jeh['session_start_date']
            st.session_state.seed_increases = _copy_seed_increases(jeh['seed_increases'])
            if 'position_edits' in jeh and jeh['position_edits']:
                st.session_state.position_edits = jeh['position_edits'].copy()
            else:
                st.session_state.position_edits = {}
            st.session_state.active_preset = "JEH"
            st.session_state[MA_ALIGNMENT_SWITCH_KEY] = bool(
                jeh.get(MA_ALIGNMENT_SWITCH_KEY, False)
            )
            st.session_state.positions_snapshot = load_preset_snapshot("JEH")
            st.session_state.trader = None
            st.rerun()
    with pr_col3:
        if st.button("KMW2", help="KMW2의 저장된 설정과 실계좌 보유분 불러오기", use_container_width=True):
            kmw2 = st.session_state.kmw2_preset
            st.session_state.initial_capital = kmw2['initial_capital']
            st.session_state.session_start_date = kmw2['session_start_date']
            st.session_state.seed_increases = _copy_seed_increases(kmw2['seed_increases'])
            if 'position_edits' in kmw2 and kmw2['position_edits']:
                st.session_state.position_edits = kmw2['position_edits'].copy()
            else:
                st.session_state.position_edits = {}
            st.session_state.active_preset = "KMW2"
            st.session_state[MA_ALIGNMENT_SWITCH_KEY] = bool(
                kmw2.get(MA_ALIGNMENT_SWITCH_KEY, False)
            )
            st.session_state.positions_snapshot = load_preset_snapshot("KMW2")
            st.session_state.trader = None
            st.rerun()
    with pr_col4:
        if st.button("JEH2", help="초기설정: 2704달러, 시작일 2025/12/22, 2026/01/15 +678, 2026/06/16 +600", use_container_width=True):
            jeh2 = st.session_state.jeh2_preset
            st.session_state.initial_capital = jeh2['initial_capital']
            st.session_state.session_start_date = jeh2['session_start_date']
            st.session_state.seed_increases = _copy_seed_increases(jeh2['seed_increases'])
            if 'position_edits' in jeh2 and jeh2['position_edits']:
                st.session_state.position_edits = jeh2['position_edits'].copy()
            else:
                st.session_state.position_edits = {}
            st.session_state.active_preset = "JEH2"
            st.session_state[MA_ALIGNMENT_SWITCH_KEY] = bool(
                jeh2.get(MA_ALIGNMENT_SWITCH_KEY, False)
            )
            st.session_state.positions_snapshot = load_preset_snapshot("JEH2")
            st.session_state.trader = None
            st.rerun()
    with pr_col5:
        if st.button("KHW", help="초기설정: 21199달러, 시작일 2026/08/17, 시드증액 없음", use_container_width=True):
            khw = st.session_state.khw_preset
            st.session_state.initial_capital = khw['initial_capital']
            st.session_state.session_start_date = khw['session_start_date']
            st.session_state.seed_increases = _copy_seed_increases(khw['seed_increases'])
            if 'position_edits' in khw and khw['position_edits']:
                st.session_state.position_edits = khw['position_edits'].copy()
            else:
                st.session_state.position_edits = {}
            st.session_state.active_preset = "KHW"
            st.session_state[MA_ALIGNMENT_SWITCH_KEY] = bool(
                khw.get(MA_ALIGNMENT_SWITCH_KEY, False)
            )
            st.session_state.positions_snapshot = load_preset_snapshot("KHW")
            st.session_state.trader = None
            st.rerun()

    show_atr70_r2_preference_control()
    ma_alignment_placeholder = None
    show_preset_max_mdd_summary()
    if _atr70_r2_ui_selected():
        st.caption("혼합매매 전환 대기·운용 중에는 저장된 투자원금·시작일·시드증액을 화면에서 재설정하지 않습니다. 운용자금은 확인된 실제 계좌 기준으로 관리합니다.")
        st.markdown("</div>", unsafe_allow_html=True)
        return ma_alignment_placeholder
    
    new_start_date = session_start_date.strftime('%Y-%m-%d')
    if new_start_date != st.session_state.session_start_date:
        st.session_state.session_start_date = new_start_date
        st.session_state.positions_snapshot = {}
        if st.session_state.get('active_preset'):
            save_preset_snapshot(st.session_state.active_preset, {})
        st.session_state.trader = None  # 트레이더 재초기화
        if st.session_state.trader:
            st.session_state.trader.clear_cache()  # 캐시 초기화
        st.rerun()  # 즉시 새로고침
    
    # 시드증액 설정
    st.subheader("💰 시드증액")

    seed_feedback = st.session_state.pop("_seed_increase_feedback", None)
    if seed_feedback:
        feedback_type, feedback_message = seed_feedback
        if feedback_type == "success":
            st.success(feedback_message)
        else:
            st.warning(feedback_message)

    preset_config_save_result = st.session_state.get('_preset_config_save_result')
    if preset_config_save_result is not None:
        ok, err = preset_config_save_result
        if ok:
            st.success("✅ 시드증액 기록이 프리셋 설정에 저장되었습니다.")
        else:
            st.warning(f"⚠️ 시드증액 기록을 로컬 fallback에 저장했습니다. GitHub 저장 실패: {err}")
    
    # 시드증액 목록 표시
    if 'seed_increases' not in st.session_state:
        st.session_state.seed_increases = []
    
    if st.session_state.seed_increases:
        st.write("**등록된 시드증액/인출:**")
        for i, seed in enumerate(st.session_state.seed_increases):
            render_seed_entry(seed, i)
    
    # 시드증액 추가
    col1, col2 = st.columns(2)
    with col1:
        seed_date = st.date_input(
            "📅 시드증액 날짜",
            value=datetime.now().date(),
            max_value=datetime.now().date(),
            key="seed_date"
        )
    with col2:
        seed_amount = st.number_input(
            "💰 증액/인출 금액 (달러)",
            min_value=-1000000.0,
            max_value=1000000.0,
            value=31000.0,
            step=1000.0,
            format="%.0f",
            help="양수: 시드증액, 음수: 시드인출",
            key="seed_amount"
        )

    if st.button("➕ 시드증액/인출 추가", use_container_width=True):
        if seed_amount != 0:
            seed_increase = {
                "date": seed_date.strftime('%Y-%m-%d'),
                "amount": seed_amount
            }
            confirm_seed_increase(seed_increase)
        else:
            st.error("❌ 금액을 입력해주세요. (0은 불가)")
    
    # 설정 변경 안내
    if st.session_state.initial_capital != 9000 or st.session_state.session_start_date != "2025-08-27":
        st.info("💡 설정이 변경되었습니다. 대시보드가 업데이트됩니다.")
    
    st.markdown("""
    </div>
    """, unsafe_allow_html=True)
    return ma_alignment_placeholder

def main():
    try:
        # 로그인 체크
        if not st.session_state.authenticated:
            login_page()
            return
    except Exception as e:
        st.error(f"페이지 로딩 오류: {str(e)}")
        if st.button("🔄 페이지 새로고침"):
            st.rerun()
        return
    
    # 메인 헤더
    st.markdown('<div class="main-header">📈 SOXL 퀀트투자 시스템</div>', unsafe_allow_html=True)
    
    # 실시간 시간 표시 (한국시간)
    from datetime import datetime, timezone, timedelta
    
    # 한국시간 (UTC+9)
    korea_tz = timezone(timedelta(hours=9))
    korea_time = datetime.now(korea_tz)
    st.info(f"🕐 한국시간: {korea_time.strftime('%Y-%m-%d %H:%M:%S')}")
    
    
    # 설정 패널 (모든 화면)
    ma_alignment_placeholder = show_mobile_settings()

    # 트레이더 초기화
    initialize_trader()
    
    # 메인 네비게이션 - 모바일 친화적
    tab1, tab2, tab3 = st.tabs([
        "📊 오늘의 매매", 
        "📈 백테스팅", 
        "⚙️ 설정"
    ])
    
    # 백테스팅 탭으로 복원 (JavaScript 사용)
    if st.session_state.get('active_tab') == 1:
        st.markdown("""
        <script>
        function selectBacktestTab() {
            // Streamlit 탭 요소 찾기
            const tabs = document.querySelectorAll('[data-baseweb="tab"]');
            if (tabs.length > 1 && tabs[1]) {
                // 백테스팅 탭(인덱스 1) 클릭
                tabs[1].click();
                return true;
            }
            return false;
        }
        
        // 즉시 시도
        if (!selectBacktestTab()) {
            // 실패 시 DOMContentLoaded 후 재시도
            if (document.readyState === 'loading') {
                document.addEventListener('DOMContentLoaded', function() {
                    setTimeout(selectBacktestTab, 100);
                });
            } else {
                // 이미 로드된 경우 약간의 지연 후 시도
                setTimeout(selectBacktestTab, 100);
            }
        }
        </script>
        """, unsafe_allow_html=True)
        # 플래그 리셋 (한 번만 실행되도록)
        st.session_state.active_tab = None
    
    with tab1:
        if _broker_daily_selected():
            show_broker_daily_fragment(st.session_state.active_preset)
        else:
            show_daily_recommendation(ma_alignment_placeholder)
    
    with tab2:
        show_backtest()
    
    with tab3:
        show_advanced_settings()

def show_dashboard():
    """대시보드 페이지"""
    st.header("🏠 대시보드")
    if _atr70_r2_ui_selected():
        show_atr70_r2_recommendation(st.session_state.get("positions_snapshot") or {})
        return
    
    if not st.session_state.trader:
        st.error("시스템이 초기화되지 않았습니다.")
        return
    
    # 시뮬레이션 실행하여 현재 상태 업데이트
    # 테스트 날짜 오버라이드 고려
    today_for_calc = st.session_state.trader.get_today_date()
    if st.session_state.trader and st.session_state.trader.test_today_override:
        today_for_calc = datetime.strptime(st.session_state.trader.test_today_override, '%Y-%m-%d')
    start_date = st.session_state.session_start_date or (today_for_calc - timedelta(days=365)).strftime('%Y-%m-%d')
    
    with st.spinner('현재 상태 계산 중...'):
        # 캐시 클리어하여 항상 최신 상태로 시뮬레이션
        st.session_state.trader.clear_cache()
        
        # 디버깅: 최신 거래일 확인
        latest_trading_day = st.session_state.trader.get_latest_trading_day()
        st.info(f"🔄 시뮬레이션 범위: {start_date} ~ {latest_trading_day.strftime('%Y-%m-%d')}")
        
        # 스냅샷 있으면 스냅샷 기반 시뮬레이션 (스냅샷에 없는 회차 생성 안 함)
        snapshot = st.session_state.get('positions_snapshot', {})
        if snapshot:
            sim_result = st.session_state.trader.simulate_from_snapshot_to_today(snapshot, start_date, quiet=False)
        else:
            sim_result = st.session_state.trader.simulate_from_start_to_today(start_date, quiet=False)
        st.session_state.sim_result = sim_result  # 로그 표시를 위해 저장
        if "error" in sim_result:
            st.error(f"시뮬레이션 실패: {sim_result['error']}")
            return
    
    # 현재 상태 요약
    col1, col2, col3, col4 = st.columns(4)
    
    with col1:
        st.metric(
            "💰 투자원금",
            f"${st.session_state.initial_capital:,.0f}",
            delta=None
        )
    
    with col2:
        if st.session_state.trader.current_mode:
            mode_display = "안전모드" if st.session_state.trader.current_mode == "SF" else "공세모드"
            st.metric(
                "🎯 현재 모드",
                mode_display
            )
        else:
            st.metric("🎯 현재 모드", "미설정")
    
    with col3:
        st.metric(
            "📦 보유 포지션",
            f"{len(st.session_state.trader.positions)}개"
        )
    
    with col4:
        st.metric(
            "💵 현금잔고",
            f"${st.session_state.trader.available_cash:,.0f}"
        )
    
    # 최근 거래일 정보
    st.subheader("📅 최근 시장 정보")
    latest_trading_day = st.session_state.trader.get_latest_trading_day()
    
    col1, col2 = st.columns(2)
    
    with col1:
        st.info(f"📅 최근 거래일: {latest_trading_day.strftime('%Y-%m-%d (%A)')}")
    
    with col2:
        if st.session_state.trader.is_regular_session_open_now():
            st.success("✅ 현재 시장 개장")
        else:
            st.warning("🚫 현재 시장 폐장")
    
    # 10/10일 매수 조건 확인 정보 표시
    if latest_trading_day.strftime('%Y-%m-%d') == '2025-10-10':
        st.subheader("🔍 10/10일 매수 조건 확인")
        
        # SOXL 데이터 가져오기
        soxl_data = st.session_state.trader.get_stock_data("SOXL", "1mo")
        if soxl_data is not None and len(soxl_data) > 0:
            # 디버깅: 데이터 범위 확인
            st.info(f"📊 SOXL 데이터 범위: {soxl_data.index[0].strftime('%Y-%m-%d')} ~ {soxl_data.index[-1].strftime('%Y-%m-%d')}")
            st.info(f"📊 총 데이터 수: {len(soxl_data)}개")
            
            # 최근 5개 날짜 표시
            recent_dates = soxl_data.index[-5:].strftime('%Y-%m-%d').tolist()
            st.info(f"📊 최근 5개 거래일: {', '.join(recent_dates)}")
            
            # 10/9일(전일)과 10/10일 데이터 찾기
            prev_date_str = '2025-10-09'
            target_date_str = '2025-10-10'
            prev_date = pd.to_datetime(prev_date_str)
            target_date = pd.to_datetime(target_date_str)
            
            # 전일(10/9) 종가 찾기
            prev_close = None
            if prev_date in soxl_data.index:
                prev_close = soxl_data.loc[prev_date, 'Close']
            else:
                for idx in soxl_data.index:
                    if idx.strftime('%Y-%m-%d') == prev_date_str:
                        prev_close = soxl_data.loc[idx, 'Close']
                        break
            
            # 당일(10/10) 종가 찾기
            daily_close = None
            if target_date in soxl_data.index:
                daily_close = soxl_data.loc[target_date, 'Close']
            else:
                for idx in soxl_data.index:
                    if idx.strftime('%Y-%m-%d') == target_date_str:
                        daily_close = soxl_data.loc[idx, 'Close']
                        break
            
            if prev_close is not None and daily_close is not None:
                # 현재 모드와 설정 가져오기
                current_config = st.session_state.trader.sf_config if st.session_state.trader.current_mode == "SF" else st.session_state.trader.ag_config
                # 매수가는 전일 종가 기준으로 계산
                buy_price = prev_close * (1 + current_config["buy_threshold"] / 100)
                
                # 매수 조건 확인
                can_buy = st.session_state.trader.can_buy_next_round()
                buy_condition = buy_price > daily_close
                
                col1, col2, col3, col4 = st.columns(4)
                with col1:
                    st.info(f"📊 10/9일 종가: ${prev_close:.2f}")
                with col2:
                    st.info(f"📊 10/10일 종가: ${daily_close:.2f}")
                with col3:
                    st.info(f"💰 매수가: ${buy_price:.2f}")
                with col4:
                    if buy_condition:
                        st.success(f"✅ 매수조건: True")
                    else:
                        st.error(f"❌ 매수조건: False")
                
                # 추가 정보
                st.info(f"🔍 매수 가능 여부: {can_buy}")
                st.info(f"📦 현재 회차: {st.session_state.trader.current_round}")
                st.info(f"💵 현금잔고: ${st.session_state.trader.available_cash:,.0f}")
            elif prev_close is None:
                st.warning("⚠️ 10/9일(전일) 데이터를 찾을 수 없습니다.")
            elif daily_close is None:
                st.warning("⚠️ 10/10일(당일) 데이터를 찾을 수 없습니다.")





def _atr70_r2_sleeve_rows(state: dict, *, market_date, order_session) -> tuple:
    """Build display rows from confirmed sleeves without valuing simulated fills."""
    from kmw2_order_ui import holding_mode, moc_management, r2_lot_moc_date

    if not isinstance(state, dict) or state.get("phase") not in {"ACTIVE", "WAITING_FLAT", "DRAINING", "CLOSED", "PAUSED"}:
        raise ValueError("혼합 전략 상태를 확인할 수 없습니다.")
    summary, holdings = [], []
    for strategy, label in (("atr", "ATR Wilder70"), ("r2", "정배열 R2")):
        sleeve = state.get(strategy)
        if not isinstance(sleeve, dict):
            if state.get("phase") == "WAITING_FLAT":
                continue
            raise ValueError("전략별 장부를 확인할 수 없습니다.")
        cash = Decimal(str(sleeve.get("cash")))
        if not cash.is_finite() or cash < 0:
            raise ValueError("전략별 현금을 확인할 수 없습니다.")
        lots = sleeve.get("lots", [])
        if isinstance(lots, dict):
            lots = list(lots.values())
        if not isinstance(lots, list):
            raise ValueError("전략별 보유내역을 확인할 수 없습니다.")
        shares = 0
        for lot in lots:
            if not isinstance(lot, dict):
                raise ValueError("전략별 보유내역을 확인할 수 없습니다.")
            quantity = lot.get("shares", 0)
            if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0:
                raise ValueError("전략별 보유수량을 확인할 수 없습니다.")
            shares += quantity
            price = Decimal(str(lot.get("entry_price", lot.get("buy_price", 0))))
            if not price.is_finite() or price < 0:
                raise ValueError("전략별 체결가를 확인할 수 없습니다.")
            if quantity:
                rules = lot.get("frozen_rules")
                mode = rules.get("mode") if isinstance(rules, dict) else None
                if strategy == "r2":
                    sale_status = moc_management(r2_lot_moc_date(lot), market_date=market_date, order_session=order_session)
                else:
                    exit_session = lot.get("exit_session")
                    if not isinstance(exit_session, str) or not exit_session:
                        sale_status = "시가 매도 일정 확인"
                    elif exit_session < order_session:
                        sale_status = "시가 매도 결과 확인"
                    else:
                        sale_status = f"시가 매도 {exit_session}"
                holdings.append({"전략": label, "모드": holding_mode(mode),
                                 "진입일": str(lot.get("entry_date", lot.get("buy_date", "-"))),
                                 "수량": quantity, "체결가": f"${price:,.2f}", "매도 관리": sale_status})
        summary.append({"전략": label, "목표 비중": "50%", "장부 현금": f"${cash:,.2f}", "SOXL 보유": shares})
    return summary, holdings


def _atr70_r2_readonly_plan(snapshot: dict) -> dict:
    """Calculate a display preview; this path cannot refresh or submit orders."""
    from kmw_order_plan import build_kmw_plan
    all_data = deepcopy(st.session_state.get("_gh_snapshot_all") or {})
    all_data["KMW2"] = deepcopy(snapshot)
    raw_configs = all_data.get("_preset_configs")
    configs = deepcopy(raw_configs) if isinstance(raw_configs, dict) else {}
    selected = configs.get("KMW2")
    selected = deepcopy(selected) if isinstance(selected, dict) else {}
    selected.update(deepcopy(st.session_state.get("kmw2_preset") or {}))
    configs["KMW2"] = selected
    all_data["_preset_configs"] = configs
    plan = build_kmw_plan(all_data, preset="KMW2", allow_stale_snapshot=True)
    if not isinstance(plan, dict):
        raise ValueError("Mixed preview unavailable")
    return plan


def _atr70_r2_order_tables(plan, state, *, enabled, waiting, signal_available) -> dict:
    """Keep conditional recommendations and saved receipts distinct per strategy."""
    from kmw2_order_ui import moc_sell_date

    plan = plan if isinstance(plan, dict) else {}
    state = state if isinstance(state, dict) else {}
    raw_tables = plan.get("strategy_order_tables")
    raw_tables = raw_tables if isinstance(raw_tables, dict) else {}
    raw_orders = plan.get("orders")
    raw_orders = raw_orders if isinstance(raw_orders, list) else []
    registered = state.get("orders")
    registered = list(registered.values()) if isinstance(registered, dict) else []
    status_labels = {"ACCEPTED": "접수 확인 · 체결 대기", "OPEN": "미체결", "PARTIALLY_FILLED": "부분체결",
                     "FILLED": "체결 확인", "CANCELLED": "취소 확인", "REJECTED": "주문 거절",
                     "SENDING": "접수 확인 중", "UNKNOWN": "접수 여부 확인 필요"}
    tables = {}
    for strategy, label in (("ATR", "ATR70 주문표"), ("R2", "R2 주문표")):
        entry = raw_tables.get(strategy)
        entry = entry if isinstance(entry, dict) else {}
        table_session = entry.get("order_date") or plan.get("order_date")
        message = str(entry.get("message") or "")
        orders = entry.get("orders", entry.get("rows"))
        if not isinstance(orders, list):
            orders = [order for order in raw_orders if isinstance(order, dict) and order.get("strategy") == strategy]
        source = "최신 표시용 주문안"
        if waiting:
            orders = []
            message = ("스위치 OFF · " if not enabled else "") + "실계좌 시작 조건 확인 대기 · 혼합 신규 주문 없음"
        elif not signal_available:
            orders = [{**deepcopy(order), "existing_order": True}
                      for order in registered if isinstance(order, dict) and order.get("strategy") == strategy
                      and (order.get("broker_order_id") or order.get("status") in status_labels)][-20:]
            message = "최신 신호 확인 불가 · 저장된 접수내역만 표시"
            source = "저장된 접수내역"
        elif not message:
            message = "정규장 시가·돌파 조건 확인 대기" if strategy == "ATR" else "현재 신규 주문 조건 미충족 또는 기존 주문 관리 중"
        if not enabled and not waiting:
            message = ("기본 동파매매 운용 중 · 기존 반반매매 신규 매수 중단 · 원래 매도 규칙 유지. 기접수 주문은 유지됩니다. "
                       if plan.get("dongpa_transition_managed") else
                       "스위치 OFF · 기본 동파매매 전환 확인 중 · 혼합 신규 매수 추천 제외 · 기존 보유분 매도 관리 유지. 기접수 주문은 유지됩니다. ") + message
        rows = []
        for order in orders:
            if not isinstance(order, dict):
                continue
            side = str(order.get("side") or "").upper()
            existing = bool(order.get("existing_order") or order.get("broker_order_id"))
            if not enabled and side == "BUY" and not existing:
                continue
            if side not in {"BUY", "SELL"}:
                continue
            kind = str(order.get("order_type") or "-")
            price = order.get("reference_price", order.get("price"))
            if kind == "MARKET" and existing and price is None:
                price = order.get("price")
            price_text = "시가 확정 후 산정" if strategy == "ATR" and side == "BUY" else "-"
            try:
                if isinstance(price, bool):
                    raise ValueError("Invalid display price")
                price_number = Decimal(str(price))
                if price_number.is_finite() and price_number > 0:
                    price_text = f"${price_number:,.2f}"
            except (ValueError, TypeError, InvalidOperation):
                pass
            market_price_note = ""
            if kind == "MOO":
                price_text = "시가 시장가"
            elif kind == "MOC":
                price_text = "종가 시장가"
            elif kind == "MARKET":
                market_price_note = (f"예산 기준 {price_text}" if price_text.startswith("$")
                                     else "접수 가격 없음 · 체결 별도 확인" if existing
                                     else price_text if side == "BUY" else "")
                if existing:
                    price_text = "시장가" + (f" · 예산 기준 {price_text}" if price_text.startswith("$") else " · 접수 가격 없음 · 체결 별도 확인")
                else:
                    price_text = "시장가" + (f" · 예산 기준 {price_text}" if price_text.startswith("$") else " · " + price_text if side == "BUY" else "")
            quantity = order.get("quantity")
            quantity = quantity if type(quantity) is int and quantity > 0 else "시가 확정 후 산정" if strategy == "ATR" and side == "BUY" else "-"
            status = str(order.get("status") or ("접수내역 확인" if existing else "조건 확인 대기"))
            status = status_labels.get(status, status)
            filled = order.get("filled_quantity", order.get("cumulative_quantity"))
            if type(filled) is int and type(quantity) is int and 0 < filled < quantity and "부분체결" not in status:
                status = "부분체결 · " + status
            if type(filled) is int and filled > 0 and type(quantity) is int and "/" not in status:
                status += f" · 체결 {filled}/{quantity}주"
            condition = str(order.get("condition") or order.get("reason") or "")
            session = order.get("order_date") or order.get("session_date")
            display_session = session if existing else session or table_session
            if existing:
                status = "저장된 주문 · " + status
                if session:
                    status += f" · 미국 주문일 {session}"
            details = " · ".join(text for text in (condition, status) if text)
            round_number = order.get("round")
            rules = order.get("frozen_rules")
            rules = rules if isinstance(rules, dict) else {}
            sleeve = state.get(strategy.lower())
            lots = sleeve.get("lots", []) if isinstance(sleeve, dict) else []
            lots = list(lots.values()) if isinstance(lots, dict) else lots
            lot_id = order.get("lot_id") or order.get("position_key")
            matches = [lot for lot in lots if isinstance(lot, dict) and lot_id and lot.get("lot_id") == lot_id] if isinstance(lots, list) else []
            lot = matches[0] if len(matches) == 1 else {}
            entry_price = ""
            mode = rules.get("mode")
            if side == "SELL" and lot:
                lot_rules = lot.get("frozen_rules")
                if isinstance(lot_rules, dict):
                    mode = lot_rules.get("mode", mode)
                try:
                    entry_value = Decimal(str(lot.get("entry_price")))
                    if entry_value.is_finite() and entry_value > 0:
                        entry_price = f"${entry_value:,.2f}"
                except (ValueError, TypeError, InvalidOperation):
                    pass
            rows.append({"매매": "매수" if side == "BUY" else "매도", "유형": kind,
                         "기준가격": price_text, "수량": quantity, "조건·상태": details,
                         "조건": condition, "상태": status, "기존주문": existing,
                         "가격설명": market_price_note,
                         "회차": round_number if type(round_number) is int and round_number > 0 else None,
                         "종목": order.get("ticker", "SOXL"), "모드": mode,
                         "주문일": display_session,
                         "주문번호": order.get("broker_order_id"),
                         "매수일": lot.get("entry_date") if side == "SELL" else None,
                         "MOC일": moc_sell_date(
                             order, order_date=display_session,
                             r2_lot=lot if strategy == "R2" else None),
                         "매수가": entry_price})
        if not rows:
            awaiting_open = strategy == "ATR" and enabled and not waiting and signal_available and entry.get("status") in {"WAITING_BREAKOUT", "WAITING_OPEN"}
            rows = [{"매매": "대기", "유형": "-", "기준가격": "시가 확정 후 산정" if awaiting_open else "-",
                     "수량": "미정" if awaiting_open else "-", "조건·상태": message,
                     "조건": "", "상태": message, "기존주문": False}]
        tables[strategy] = {"label": label, "message": message, "rows": rows, "source": source,
                            "order_date": table_session}
    return tables


def show_atr70_r2_order_tables(plan, state, *, enabled, waiting=False, signal_available=True, snapshot=None):
    """Match the standard buy/sell view while retaining strategy order details."""
    from kmw2_order_ui import dongpa_order_table, show_order_recommendations
    from order_table_ui import ORDER_TABLE_CSS, render_order_table_html

    hybrid = isinstance(snapshot, dict) and isinstance(snapshot.get("strategyTransition"), dict) and snapshot["strategyTransition"].get("mode") == "DONGPA"
    carried_plan = plan
    if hybrid and isinstance(plan, dict):
        carried_plan = {**plan, "strategy_order_tables": plan.get("carried_mixed_tables", {}), "orders": []}
    tables = _atr70_r2_order_tables(carried_plan, state, enabled=enabled and not hybrid, waiting=waiting, signal_available=signal_available)
    if hybrid:
        tables = {"DONGPA": dongpa_order_table(plan, snapshot, signal_available=signal_available), **tables}
    if signal_available and isinstance(plan, dict):
        if plan.get("order_date"):
            st.caption("표시용 주문안 · 미국 주문일 " + str(plan["order_date"]))
        if plan.get("generated_at"):
            st.caption("주문안 계산 시각: " + str(plan["generated_at"]))
        if plan.get("snapshot_fresh") is False:
            st.caption("과거 저장 장부의 미리보기입니다. 실제 주문 전 확정 체결과 잔고를 갱신합니다.")
    mixed_status = snapshot.get("atr70_r2_status") if isinstance(snapshot, dict) else None
    mixed_status = mixed_status if isinstance(mixed_status, dict) else {}
    show_order_recommendations(
        tables, waiting=waiting, signal_available=signal_available,
        mixed_phase=plan.get("mixed_phase") if isinstance(plan, dict) else None,
        error_code=mixed_status.get("error_code"),
    )
    with st.expander("📑 전략별 주문 상세", expanded=False):
        st.markdown(ORDER_TABLE_CSS, unsafe_allow_html=True)
        for strategy in tables:
            table = tables[strategy]
            st.subheader(table["label"])
            st.markdown(render_order_table_html(table, strategy), unsafe_allow_html=True)
    st.caption("실제 주문 전송과 체결 상태는 자동매매 관리 화면에서 확인합니다. 접수된 주문은 신규 추천과 구분해 표시합니다.")


def show_atr70_r2_recommendation(snapshot: dict, ma_alignment_placeholder=None):
    """Display the live mixed ledger instead of rebuilding a legacy simulation."""
    from kmw2_order_ui import holding_moc_date, holding_mode, moc_management, sell_display_dates, style_holdings

    enabled = bool((st.session_state.get("kmw2_preset") or {}).get(ATR70_R2_SWITCH_KEY, False))
    state = snapshot.get(ATR70_R2_STATE_KEY)
    transition = snapshot.get("strategyTransition")
    hybrid = isinstance(transition, dict) and transition.get("mode") == "DONGPA" and state is not None
    if ma_alignment_placeholder is not None:
        ma_alignment_placeholder.info("KMW2 기본 동파매매 · 기존 반반매매 보유분은 원래 매도 규칙으로 관리합니다." if hybrid
                                      else "KMW2 반반매매 (ATR70-R2) · R2 정배열 판단은 혼합 전략에서 관리합니다.")
    st.subheader("🔀 KMW2 · 기본 동파매매 / 기존 반반매매 보유분 관리" if hybrid else "🔀 KMW2 · 반반매매 (ATR70-R2)")
    live_start = _atr70_r2_live_start(snapshot)
    if live_start:
        capital, started = live_start
        st.caption(f"최초 반반매매 시작일 {started} · 시작자금 ${capital:,.2f} · 기존 보유분 관리" if hybrid
                   else f"실계좌 운용 시작일 {started} · 시작자금 ${capital:,.2f} · ATR70 50% + R2 50%")
    if state is None or (isinstance(state, dict) and state.get("phase") == "WAITING_FLAT"):
        st.warning(_atr70_r2_waiting_message(snapshot))
        st.write("자동매매 엔진이 실제 SOXL 잔고 0주·미체결 및 활성 예약 없음·USD 예수금과 추정 예수금 일치를 확인한 뒤 운용자금을 반반 배분합니다.")
        rows = [{"회차": value.get("round"), "매수일": key.split("_", 1)[1],
                 "수량": value.get("shares"), "매수가": value.get("buy_price"),
                 "매도 조건": "기존 목표가·보유기한 유지"}
                for key, value in snapshot.items()
                if re.fullmatch(r"[1-9][0-9]*_\d{4}-\d{2}-\d{2}", key) and isinstance(value, dict)]
        if rows:
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        st.caption("화면의 보유수량이 0이더라도 실제 계좌 확인 전에는 혼합매매를 시작하지 않습니다.")
        try:
            plan = _atr70_r2_readonly_plan(snapshot)
            signal_available = True
        except Exception:
            plan, signal_available = None, False
        if isinstance(plan, dict):
            from kmw2_order_ui import moc_sell_date
            sells = [{"종목": order.get("ticker", "SOXL"), "매매": "매도", "수량": order.get("quantity"),
                      "주문 유형": order.get("order_type"), "가격": order.get("price"),
                      "MOC 예정일 (미국)": moc_sell_date(order, order_date=plan.get("order_date"))}
                     for order in (plan.get("orders") or []) if isinstance(order, dict) and order.get("side") == "SELL"]
            if sells:
                st.write("**전환 전 기존 보유분 매도 주문안**")
                st.dataframe(pd.DataFrame(sells), use_container_width=True, hide_index=True)
        show_atr70_r2_order_tables(plan, state, enabled=enabled, waiting=True, signal_available=signal_available)
        return
    market_date, order_session = sell_display_dates()
    try:
        summary, holdings = _atr70_r2_sleeve_rows(state, market_date=market_date, order_session=order_session)
    except (ValueError, TypeError, InvalidOperation):
        st.error("혼합 전략 장부를 확인하지 못했습니다. 자동매매 관리 화면에서 상태를 확인해 주세요.")
        show_atr70_r2_order_tables(None, state, enabled=enabled, signal_available=False)
        return
    try:
        preview = _atr70_r2_readonly_plan(snapshot)
        signal_available = True
    except Exception:
        preview, signal_available = None, False
    if hybrid:
        st.info("기존 반반매매 보유분은 원래 매도 규칙을 유지합니다. 동파는 별도로 배정된 현금으로 운용하며 기존 보유분의 순매도대금은 확인 후 동파 자금에 더합니다.")
        if enabled:
            st.warning("반반매매 재전환 대기 · 동파 신규 매수 중단 · 기존 동파와 반반매매 보유분의 매도 관리는 유지합니다.")
        st.metric("💵 기본 동파 장부 현금", f"${float(snapshot.get('available_cash', 0)):,.2f}")
        legacy_quantity = 0
        expiry_by_key = {row.get("position_key"): row.get("expiry_date")
                         for row in (preview or {}).get("snapshot_positions", []) if isinstance(row, dict)}
        for key, lot in snapshot.items():
            if re.fullmatch(r"[1-9][0-9]*_\d{4}-\d{2}-\d{2}", key) and isinstance(lot, dict):
                quantity = int(lot.get("shares", 0))
                legacy_quantity += quantity
                if quantity:
                    entry_date = key.split("_", 1)[1]
                    expiry = expiry_by_key.get(key) or holding_moc_date(entry_date, lot.get("max_hold_days"))
                    holdings.append({"전략": "기본 동파", "모드": holding_mode(lot.get("mode")), "진입일": entry_date,
                                     "수량": quantity, "체결가": f"${float(lot['buy_price']):,.2f}",
                                     "매도 관리": moc_management(expiry, market_date=market_date, order_session=order_session)})
        for row in summary:
            row["목표 비중"] = "기존 보유 관리"
        summary.insert(0, {"전략": "기본 동파", "목표 비중": "전환된 현금", "장부 현금": f"${float(snapshot.get('available_cash', 0)):,.2f}", "SOXL 보유": legacy_quantity})
    elif enabled:
        st.success("혼합 전략 설정 켜짐 · 각 전략의 현금과 보유수량을 따로 관리합니다. 자동매매 실행 상태는 관리 화면에서 확인합니다.")
    else:
        st.warning("기본 동파매매 전환 확인 중 · 반반매매 신규 매수 중단 · 기존 보유분 청산 관리 유지. 예약금을 뺀 현금부터 동파에 배정합니다.")
    show_atr70_r2_order_tables(preview, state, enabled=enabled, signal_available=signal_available, snapshot=snapshot)
    st.subheader("💼 포트폴리오 현황")
    if summary:
        st.write("**전략별 장부 현금·보유수량**")
        st.dataframe(pd.DataFrame(summary), use_container_width=True, hide_index=True)
    if holdings:
        st.write("**확인된 보유분**")
        st.dataframe(style_holdings(holdings), use_container_width=True, hide_index=True,
                     column_config={"매도 관리": st.column_config.TextColumn(
                         help="미국 거래일 기준. 보유분이 남아 있을 경우의 청산 일정입니다.")})
    else:
        st.info("저장된 혼합 전략 보유분이 없습니다.")
    reserve_rate = state.get("fee_rate")
    if reserve_rate is not None:
        try:
            if isinstance(reserve_rate, bool):
                raise ValueError("Invalid fee reserve")
            reserve_rate = Decimal(str(reserve_rate))
            if not reserve_rate.is_finite() or not Decimal("0") <= reserve_rate < Decimal("1"):
                raise ValueError("Invalid fee reserve")
        except (ValueError, TypeError, InvalidOperation):
            st.caption("비용 여유분 설정을 확인할 수 없습니다.")
        else:
            st.caption(f"비용 여유분 {reserve_rate * 100:.2f}%는 추정 비용이며 실제 브로커 수수료와 다를 수 있습니다.")
    status = snapshot.get("atr70_r2_status")
    if isinstance(status, dict):
        labels = {"WAITING": "다음 실행 조건 대기", "DIRECT_ACCEPTED": "주문 접수 확인", "BLOCKED": "실행 확인 필요", "UNKNOWN": "접수 여부 확인 필요"}
        if status.get("state") in labels:
            st.caption("엔진 상태: " + labels[status["state"]])
        if status.get("error_code"):
            st.warning("자동매매 관리 화면에서 실행 상태를 확인해 주세요.")
    st.caption("기존 반반매매의 예약금과 동파 운용 현금은 별도 관리합니다. 실시간 잔고·체결 상태는 자동매매 관리 화면에서 확인합니다." if hybrid
               else "월중 비중은 변동하며 매월 첫 미국 거래일에 50:50을 목표로 조정합니다. 실시간 잔고와 체결 상태는 자동매매 관리 화면에서 확인합니다.")


def _broker_daily_selected(expected_preset=None):
    """Only the selected confirmed live account participates in this view."""
    snapshot = st.session_state.get("positions_snapshot") or {}
    selected = st.session_state.get("active_preset")
    return (selected in ("KMW", "KMW2", "JEH", "JEH2", "KHW")
            and (expected_preset is None or selected == expected_preset)
            and ((isinstance(snapshot, dict) and "broker_sync" in snapshot)
                 or selected in st.session_state.get("_broker_daily_presets", [])))


@st.fragment(run_every="60s")
def show_broker_daily_fragment(expected_preset):
    # A previously registered timer may fire after the user selects another
    # preset. Never run another account from a previously registered timer.
    if (st.session_state.get("active_preset") != expected_preset
            or expected_preset not in ("KMW", "KMW2", "JEH", "JEH2", "KHW")):
        return
    seen = st.session_state.get("_broker_daily_presets", [])
    if expected_preset not in seen:
        st.session_state._broker_daily_presets = [*seen, expected_preset]
    st.caption(f"화면이 열려 있으면 1분마다 {expected_preset}의 저장된 실제 체결 장부를 다시 확인합니다.")
    show_daily_recommendation(broker_only=True)


def _show_broker_daily_snapshot_status(snapshot, now=None):
    """Distinguish the confirmed inventory checkpoint from quote freshness."""
    from kmw_order_plan import ET, completed_trading_date

    current = now if now is not None else datetime.now(ET)
    expected = completed_trading_date(current.astimezone(ET)).isoformat()
    recorded = snapshot.get("as_of_date")
    st.caption(f"실제 체결 반영일: {recorded or '확인 불가'} · 체결 확인 기준일: {expected}")
    sync = snapshot.get("broker_sync")
    try:
        valid = (isinstance(sync, dict) and type(sync.get("version")) is int and sync["version"] == 1
                 and isinstance(sync.get("executions"), dict)
                 and isinstance(recorded, str)
                 and datetime.strptime(recorded, "%Y-%m-%d").strftime("%Y-%m-%d") == recorded)
    except (TypeError, ValueError):
        valid = False
    if not valid or recorded != expected:
        st.warning(f"체결 동기화 대기 · 저장 장부 기준일 {recorded or '확인 불가'} / 필요한 기준일 {expected}. "
                   "저장 보유분이 실계좌 최신 내역이 아닐 수 있어 현재 매수·매도 추천 계산을 기다립니다.")
        st.info("자동주문 엔진의 확정 체결 갱신을 기다립니다. 아래는 이전 저장 내역이며, 시세로 매도나 신규 매수를 추정하지 않습니다.")
        rows = [{"회차": lot.get("round"), "매수일": key.split("_", 1)[1],
                 "저장 수량": lot.get("shares"), "저장 매수가": lot.get("buy_price")}
                for key, lot in snapshot.items()
                if isinstance(key, str) and re.fullmatch(r"[1-9][0-9]*_\d{4}-\d{2}-\d{2}", key)
                and isinstance(lot, dict)]
        if rows:
            st.subheader("📦 이전 저장 보유내역 · 체결 동기화 대기")
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        return False
    return True


def show_daily_recommendation(ma_alignment_placeholder=None, *, broker_only=False):
    """일일 매매 추천 페이지"""
    st.header("📊 일일 매매 추천")
    
    # 매 실행 시 스냅샷 로드 (로컬 우선 → GitHub fallback). preset 선택 시 수량 정확도 보장
    if st.session_state.get('active_preset'):
        st.session_state.positions_snapshot = load_preset_snapshot(st.session_state.active_preset)
        # 이중 안전장치: 로드 결과가 비어있으면 로컬 파일에서 직접 로드
        if not st.session_state.positions_snapshot:
            try:
                path = Path(__file__).resolve().parent / _GH_SNAPSHOT_PATH
                if path.exists():
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    st.session_state.positions_snapshot = data.get(st.session_state.active_preset, {})
            except Exception:
                pass

        if not st.session_state.positions_snapshot:
            st.error(
                "프리셋 스냅샷을 불러오지 못했습니다. 실제 체결 수량 보호를 위해 "
                "전체 재시뮬레이션과 자동 저장을 중단합니다."
            )
            st.caption("Streamlit Secrets의 GITHUB_TOKEN과 GitHub 연결 상태를 확인한 뒤 다시 시도해주세요.")
            return
    if broker_only and (st.session_state.get("active_preset") not in ("KMW", "KMW2", "JEH", "JEH2", "KHW")
                        or "broker_sync" not in (st.session_state.get("positions_snapshot") or {})):
        st.warning("확정 체결 장부를 확인하지 못해 추천 계산을 보류했습니다. 저장 장부를 다시 확인합니다.")
        return
    snapshot = st.session_state.get("positions_snapshot") or {}
    if ("broker_sync" in snapshot and _broker_daily_selected()
            and not _show_broker_daily_snapshot_status(snapshot)):
        if _atr70_r2_ui_selected():
            show_atr70_r2_order_tables(None, snapshot.get(ATR70_R2_STATE_KEY),
                enabled=bool((st.session_state.get("kmw2_preset") or {}).get(ATR70_R2_SWITCH_KEY, False)),
                signal_available=False, snapshot=snapshot)
        return
    if _atr70_r2_ui_selected():
        show_atr70_r2_recommendation(st.session_state.get("positions_snapshot") or {}, ma_alignment_placeholder)
        return
    if not st.session_state.trader:
        st.error("시스템이 초기화되지 않았습니다.")
        return
    
    # 시뮬레이션 실행 - 캐시를 클리어하여 최신 상태 반영
    # 테스트 날짜 오버라이드 고려
    today_for_calc = st.session_state.trader.get_today_date()
    if st.session_state.trader and st.session_state.trader.test_today_override:
        today_for_calc = datetime.strptime(st.session_state.trader.test_today_override, '%Y-%m-%d')
    start_date = st.session_state.session_start_date or (today_for_calc - timedelta(days=365)).strftime('%Y-%m-%d')
    
    with st.spinner('현재 상태 계산 중...'):
        # 캐시 클리어하여 항상 최신 상태로 시뮬레이션
        st.session_state.trader.clear_cache()
        
        # 디버깅: 최신 거래일 확인
        latest_trading_day = st.session_state.trader.get_latest_trading_day()
        st.info(f"🔄 일일 추천 시뮬레이션 범위: {start_date} ~ {latest_trading_day.strftime('%Y-%m-%d')}")
        
        # 스냅샷이 있으면 스냅샷 기반 시뮬레이션 (스냅샷에 없는 회차는 생성되지 않음)
        # 스냅샷이 없으면 기존처럼 처음부터 시뮬레이션
        snapshot = st.session_state.get('positions_snapshot', {})
        if snapshot:
            sim_result = (st.session_state.trader.restore_real_positions(snapshot)
                          if "broker_sync" in snapshot
                          else st.session_state.trader.simulate_from_snapshot_to_today(snapshot, start_date, quiet=True))
        else:
            sim_result = st.session_state.trader.simulate_from_start_to_today(start_date, quiet=True)
        if "error" in sim_result:
            st.error(f"시뮬레이션 실패: {sim_result['error']}")
            return
        
        # 체결된 포지션 수량은 스냅샷/시뮬레이션의 shares 값을 원천값으로 사용한다.
        # 금액/가격으로 다시 산출하면 추천 수량과 매도 표시 수량이 어긋날 수 있다.
        
        # 같은 날짜 포지션 중복 제거 (3/12 등 중복 표시 버그 대응)
        _deduplicate_positions_by_date(st.session_state.trader, snapshot or {})
        
        # 스냅샷 수량을 포지션에 명시 적용 (매도추천 리스트 수량이 스냅샷과 일치하도록)
        if snapshot:
            for pos in st.session_state.trader.positions:
                buy_date_str = pos['buy_date'].strftime('%Y-%m-%d') if isinstance(pos['buy_date'], (datetime, pd.Timestamp)) else str(pos['buy_date'])
                snap_key = f"{pos['round']}_{buy_date_str}"
                saved = snapshot.get(snap_key)
                if not saved:
                    for sk, sv in snapshot.items():
                        if sk.endswith(f"_{buy_date_str}"):
                            saved = sv
                            break
                if saved:
                    pos['shares'] = int(saved['shares'])
                    pos['buy_price'] = float(saved['buy_price'])
                    pos['amount'] = pos['shares'] * pos['buy_price']
        
        # [수정] 스냅샷 적용 후 current_round 재계산 (보유 N개 → N+1회차, 보유 0 → 1회차)
        if st.session_state.trader.positions:
            st.session_state.trader.current_round = len(st.session_state.trader.positions) + 1
        else:
            st.session_state.trader.current_round = 1
        
        # 시뮬레이션 후 수동 편집 포지션 복원 (스냅샷보다 우선)
        if 'position_edits' in st.session_state and st.session_state.position_edits:
            for pos_idx, pos in enumerate(st.session_state.trader.positions):
                buy_date_str = pos['buy_date'].strftime('%Y-%m-%d') if isinstance(pos['buy_date'], (datetime, pd.Timestamp)) else str(pos['buy_date'])
                
                for position_key, edit_info in st.session_state.position_edits.items():
                    key_parts = position_key.split('_')
                    if len(key_parts) >= 2:
                        key_round = int(key_parts[0])
                        key_date = key_parts[1]
                        
                        if pos['round'] == key_round and buy_date_str == key_date:
                            st.session_state.trader.update_position(
                                pos_idx,
                                edit_info['shares'],
                                edit_info['buy_price']
                            )
                            break
        
        # 일일 추천 생성 (이미 simulate+스냅샷복원+병합 완료했으므로 skip_simulate=True)
        # 스냅샷 있으면 preserve_snapshot_shares=True로 모드 재검증 시 수량 덮어쓰기 방지
        recommendation = st.session_state.trader.get_daily_recommendation(
            skip_simulate=True, preserve_snapshot_shares=bool(snapshot)
        )
        if "error" in recommendation:
            # 데이터가 불완전한 실행 결과로 스냅샷/예수금을 저장하지 않는다.
            st.error(f"추천 생성 실패: {recommendation['error']}")
            st.info("잠시 후 다시 시도해주세요. 기존 체결 스냅샷은 변경되지 않았습니다.")
            return

        # Daily recommendation is read-only when the persisted positions did not
        # change. Verification helpers may inspect/rebuild transient positions;
        # they must not silently rewrite the confirmed account cash balance.
        cash_restored = _restore_snapshot_cash_when_positions_unchanged(
            st.session_state.trader, snapshot or {}
        )
        if cash_restored:
            _sync_recommendation_portfolio_cash(
                recommendation, st.session_state.trader
            )
        
        # 시뮬레이션 결과를 스냅샷으로 저장 (표시와 동기화 - 매도된 포지션 제거)
        # preset일 때: 원본 스냅샷의 수량 유지 (시뮬레이션 결과로 덮어쓰지 않음)
        current_snapshot = _build_snapshot_from_positions(st.session_state.trader, snapshot or {})
        for pos in st.session_state.trader.positions:
            buy_date_str = pos['buy_date'].strftime('%Y-%m-%d') if isinstance(pos['buy_date'], (datetime, pd.Timestamp)) else str(pos['buy_date'])
            snap_key = f"{pos['round']}_{buy_date_str}"
            # preset 스냅샷에 있으면 원본 수량 유지, 없으면 시뮬레이션 결과 사용 (스냅샷 이후 신규 매수)
            saved = snapshot.get(snap_key) if snapshot else None
            if not saved and snapshot:
                for sk, sv in snapshot.items():
                    if sk.endswith(f"_{buy_date_str}"):
                        saved = sv
                        break
            if saved:
                position_payload = {
                    'shares': int(saved['shares']),
                    'buy_price': float(pos['buy_price']),
                    'amount': float(saved['shares']) * float(pos['buy_price']),
                    'round': int(pos['round']),
                    'mode': str(pos.get('mode') or saved.get('mode') or 'SF'),
                }
                current_snapshot[snap_key] = _preserve_position_strategy_fields(
                    position_payload, pos, saved
                )
            else:
                position_payload = {
                    'shares': int(pos['shares']),
                    'buy_price': float(pos['buy_price']),
                    'amount': float(pos['amount']),
                    'round': int(pos['round']),
                    'mode': str(pos.get('mode') or 'SF'),
                }
                current_snapshot[snap_key] = _preserve_position_strategy_fields(
                    position_payload, pos
                )
        current_snapshot['available_cash'] = float(getattr(st.session_state.trader, 'available_cash', 0.0) or 0.0)
        current_snapshot['processed_seed_dates'] = sorted(list(getattr(st.session_state.trader, 'processed_seed_dates', set()) or []))
        pending_buy = _pending_buy_from_recommendation(
            st.session_state.trader,
            recommendation,
        )
        if pending_buy:
            current_snapshot["pending_buy"] = pending_buy
        else:
            current_snapshot.pop("pending_buy", None)
        _preserve_broker_snapshot_metadata(current_snapshot, snapshot or {})
        st.session_state.positions_snapshot = current_snapshot
        
        # 포지션이 있으면 GitHub에 영구 저장.
        # 주말/휴장일이어도 새 확정 거래일 포지션이 생겼으면 저장한다.
        # 매도처리된 포지션은 positions에서 제외되므로 current_snapshot에 자동 반영됨
        st.session_state._gh_save_result = None
        if (
            current_snapshot
            and st.session_state.get('active_preset')
            and _should_auto_save_snapshot(snapshot, current_snapshot)
        ):
            ok, err = save_preset_snapshot(st.session_state.active_preset, current_snapshot)
            st.session_state._gh_save_result = (ok, err)

        # 현재 프리셋 전환은 현재 프리셋만 갱신한다. 여기서 나머지 4개까지
        # 재시뮬레이션하면 단순 버튼 클릭 한 번에 Yahoo 요청이 수십 건 발생한다.
    
    market_data_fallbacks = st.session_state.trader.get_stock_data_fallbacks()
    if market_data_fallbacks:
        fallback_labels = sorted({
            f"{item['symbol']}({item['latest_date']})"
            for item in market_data_fallbacks
        })
        st.warning(
            "⚠️ 시세 제공처의 일시 오류로 마지막 정상 데이터를 사용했습니다: "
            + ", ".join(fallback_labels)
            + ". 주문 전 화면의 기준일을 확인해주세요."
        )
    
    # 데이터 경고 표시 (Close가 None인 날짜들)
    if hasattr(st.session_state.trader, '_data_warnings') and st.session_state.trader._data_warnings:
        unique_warnings = list(set(st.session_state.trader._data_warnings))
        if unique_warnings:
            st.warning(f"⚠️ **데이터 경고**: 다음 날짜들의 Close 값이 None이어서 제거되었습니다: {', '.join(sorted(unique_warnings))}")
            st.info("💡 수동 보정이 필요할 수 있습니다. `soxl_quant_system.py`의 `manual_corrections` 딕셔너리에 추가하세요.")
    
    # 최근 10일 SOXL 종가 데이터 확인 (원본 API 응답 기준)
    try:
        # SOXL 데이터를 가져와서 API 응답에서 누락된 날짜 확인
        soxl_data = st.session_state.trader.get_stock_data("SOXL", "1mo")
        
        # 원본 API 응답에서 Close가 None이었던 날짜 확인 (수동 보정 포함)
        if hasattr(st.session_state.trader, '_api_missing_close_dates'):
            api_missing = st.session_state.trader._api_missing_close_dates.get("SOXL", [])
            if api_missing:
                # 최근 10일 내의 날짜만 필터링
                today = datetime.now().date()
                recent_missing = []
                for date_str in api_missing:
                    try:
                        date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
                        if (today - date_obj).days <= 10:
                            recent_missing.append(date_str)
                    except:
                        pass
                
                if recent_missing:
                    # 수동 보정 정보 가져오기
                    manual_corrections_info = {}
                    if hasattr(st.session_state.trader, '_manual_corrections_info'):
                        manual_corrections_info = st.session_state.trader._manual_corrections_info.get("SOXL", {})
                    
                    # 원본 API 값 정보 가져오기
                    api_original_values = {}
                    if hasattr(st.session_state.trader, '_api_original_values'):
                        api_original_values = st.session_state.trader._api_original_values.get("SOXL", {})
                    
                    # 경고 메시지 생성
                    warning_lines = []
                    for date_str in sorted(recent_missing):
                        original_value = api_original_values.get(date_str)
                        correction_info = manual_corrections_info.get(date_str)
                        
                        if correction_info:
                            # 수동 보정이 적용된 경우
                            corrected_close = correction_info.get('corrected_close')
                            if original_value is None:
                                warning_lines.append(f"- **{date_str}**: API 값 없음 → 수동 보정: ${corrected_close:.2f}")
                            else:
                                warning_lines.append(f"- **{date_str}**: API 값 ${original_value:.2f} → 수동 보정: ${corrected_close:.2f}")
                        else:
                            # 수동 보정이 없는 경우
                            if original_value is None:
                                warning_lines.append(f"- **{date_str}**: API 값 없음")
                            else:
                                warning_lines.append(f"- **{date_str}**: API 값 ${original_value:.2f} (제거됨)")
                    
                    st.warning("⚠️ **최근 10일 SOXL 종가 데이터 확인**:")
                    for line in warning_lines:
                        st.markdown(line)
                    st.info("💡 수동 보정이 적용된 날짜는 거래가 없었거나 데이터 제공 오류일 수 있습니다.")
    except Exception as e:
        st.warning(f"⚠️ 최근 10일 SOXL 종가 데이터 확인 중 오류 발생: {str(e)}")
    
    # 데이터 기준 상태 표시
    data_last = recommendation.get('data_last_date', '')
    basis_date = recommendation.get('basis_date', '')
    buy_order_date = recommendation.get('buy_order_date', '')
    market_closed = recommendation.get('market_closed', True)
    market_status = "장 마감" if market_closed else "장중"
    market_icon = "🔴" if not market_closed else "🟢"
    status_text = f"{market_icon} 미국시장: **{market_status}** · 확정종가: **{data_last}**까지 반영 · 추천 계산: **{basis_date} 종가** 기준"
    if buy_order_date:
        status_text += f" · 매수 주문일: **{buy_order_date}**"
    st.info(status_text)
    
    # GitHub 스냅샷 저장 결과 표시
    save_result = st.session_state.get('_gh_save_result')
    if save_result is not None:
        ok, err = save_result
        if ok:
            st.success("✅ 포지션 스냅샷이 GitHub에 저장되었습니다. (PC/폰 동기화)")
        else:
            st.error(f"❌ GitHub 스냅샷 저장 실패: {err}")
            st.caption("Streamlit Cloud → Settings → Secrets에 GITHUB_TOKEN이 있는지 확인해주세요.")

    # 기본 정보 - 모바일 최적화
    col1, col2 = st.columns(2)
    
    with col1:
        st.metric("📅 날짜", recommendation['date'])
        mode_name = "안전모드" if recommendation['mode'] == "SF" else "공세모드"
        mode_class = "mode-sf" if recommendation['mode'] == "SF" else "mode-ag"
        st.markdown(f"<div class='{mode_class}'>🎯 모드: {recommendation['mode']} ({mode_name})</div>", unsafe_allow_html=True)
        strategy_name = recommendation.get("strategy_name")
        if strategy_name:
            st.caption(f"적용 매수 전략: {strategy_name}")
        
    with col2:
        one_week_rsi = recommendation.get('qqq_one_week_ago_rsi')
        two_weeks_rsi = recommendation.get('qqq_two_weeks_ago_rsi')
        if one_week_rsi is not None:
            if two_weeks_rsi is not None:
                st.metric("📊 QQQ 주간 RSI", f"1주전: {one_week_rsi:.2f} | 2주전: {two_weeks_rsi:.2f}")
            else:
                st.metric("📊 QQQ 주간 RSI", f"1주전: {one_week_rsi:.2f}")
        else:
            st.metric("📊 QQQ 주간 RSI", "계산 불가")
        st.metric("💰 SOXL 현재가", f"${recommendation['soxl_current_price']:.2f}")
    
    # 매매 추천
    st.subheader("📋 주문일 기준 매매 추천")
    
    col1, col2 = st.columns(2)
    
    with col1:
        st.subheader("🟢 매수 추천")
        # 잔여 예수금 표시
        available_cash = recommendation['portfolio']['available_cash']
        st.metric("💵 잔여 예수금", f"${available_cash:,.0f}")
        
        if recommendation['can_buy']:
            buy_round = recommendation['next_buy_round']
            # 현재 모드의 split_ratios에서 해당 회차 비중(%) 가져오기
            current_config = recommendation.get("active_config")
            if not isinstance(current_config, dict):
                current_config = st.session_state.trader.get_current_config()
            split_ratios = current_config.get("split_ratios", [])
            buy_ratio_pct = split_ratios[buy_round - 1] * 100 if buy_round <= len(split_ratios) else 0
            st.success(f"✅ {buy_order_date} 매수 추천: {buy_round}회차 (비중 {buy_ratio_pct:.1f}%)")
            st.info(f"📅 주문일: **{buy_order_date}** · 계산 기준: **{basis_date} 종가**")
            st.info(f"💰 매수가: \\${recommendation['buy_price']:.2f} (LOC 주문)")
            st.info(f"💵 매수금액: \\${recommendation['next_buy_amount']:,.0f}")
            inv_base = float(
                getattr(st.session_state.trader, "compound_reference_seed", 0.0)
                if getattr(st.session_state.trader, "profit_loss_compounding_enabled", False)
                else st.session_state.trader.current_investment_capital
            )
            ratio_dec = float(split_ratios[buy_round - 1]) if buy_round <= len(split_ratios) else 0.0
            calc_amt = inv_base * ratio_dec
            st.caption(
                f"📐 계산식: 기준시드 \\${inv_base:,.0f} × 비중 {buy_ratio_pct:.1f}% "
                f"(×{ratio_dec:.4f}) = \\${calc_amt:,.0f}"
            )
            shares = int(recommendation['next_buy_amount'] / recommendation['buy_price'])
            st.info(f"📦 매수주식수: {shares}주")
            
            # 예수금 부족 시 안내
            if available_cash < recommendation['next_buy_amount']:
                affordability = calculate_cash_limited_order(
                    target_amount=recommendation['next_buy_amount'],
                    available_cash=available_cash,
                    buy_price=recommendation['buy_price'],
                )
                st.warning(
                    f"⚠️ 예수금 부족: 목표 \\${recommendation['next_buy_amount']:,.0f} · "
                    f"보유 예수금 \\${available_cash:,.0f} · "
                    f"부족액 \\${affordability['cash_shortfall']:,.0f}"
                )
                st.info(
                    f"💡 가능한 매수: {affordability['possible_shares']}주 "
                    f"(주문금액 약 \\${affordability['possible_amount']:,.0f} · "
                    f"주문 후 잔액 약 \\${affordability['remaining_cash']:,.0f})"
                )
            
            # 장중 주문 가이드(현재가가 존재하는 경우 간단 안내)
            current_price = recommendation.get('soxl_current_price')
            if current_price:
                if current_price >= recommendation['buy_price']:
                    st.caption("현재가가 매수가 이상입니다. 즉시 체결 원하면 지정가/시장가, 또는 슬리피지 제한을 원하면 스톱-리밋(Stop=매수가, Limit≈매수가×1.002) 고려")
                else:
                    st.caption("현재가가 매수가 미만입니다. 당일 유효(DAY) 지정가로 매수가를 걸어두면 터치 시 체결")
        else:
            current_config = recommendation.get("active_config")
            if not isinstance(current_config, dict):
                current_config = st.session_state.trader.get_current_config()
            if st.session_state.trader.current_round > current_config["split_count"]:
                st.warning("🔴 매수 불가: 모든 분할매수 완료")
            else:
                st.warning("🔴 매수 불가: 시드 부족")
                if available_cash > 0:
                    st.info(f"💡 잔여 예수금: \\${available_cash:,.0f} (목표 금액 \\${recommendation['next_buy_amount']:,.0f} 미만)")
        
        # ── 매수 체결 완료 확인 ──────────────────────────────────────────
        # 자동 연동 계좌는 실제 체결과 대조할 입력만 저장하고,
        # 기존 수동 계좌는 확인한 체결을 보유내역에 직접 반영한다.
        snapshot_for_btn = st.session_state.get('positions_snapshot', {})
        with st.expander("✅ 매수 체결 완료 확인 (스냅샷 반영)", expanded=False):
            if "broker_sync" in snapshot_for_btn:
                st.caption("수동 매수 체결 내용을 저장하면 실제 체결과 대조한 뒤 보유내역에 반영됩니다.")
            else:
                st.caption("실제로 매수 체결하셨나요? 아래에서 확인하면 스냅샷에 저장됩니다.")
            
            # 기본값: 추천 회차/가격/수량
            default_round = recommendation.get('next_buy_round') or st.session_state.trader.current_round
            default_buy_price = recommendation.get('buy_price', 0.0)
            default_shares = max(1, int(recommendation.get('next_buy_amount', 0) / default_buy_price)) if default_buy_price > 0 else 1
            
            confirm_date = st.date_input(
                "체결일",
                value=datetime.now().date(),
                key="confirm_buy_date"
            )
            confirm_round = st.number_input(
                "회차",
                min_value=1,
                value=int(default_round),
                step=1,
                key="confirm_buy_round"
            )
            confirm_price = st.number_input(
                "체결가 ($)",
                min_value=0.01,
                value=float(default_buy_price) if default_buy_price > 0 else 1.0,
                step=0.01,
                format="%.2f",
                key="confirm_buy_price"
            )
            confirm_shares = st.number_input(
                "체결 수량 (주)",
                min_value=1,
                value=int(default_shares),
                step=1,
                key="confirm_buy_shares"
            )
            confirm_amount = confirm_shares * confirm_price
            st.write(f"**투자금액: ${confirm_amount:,.0f}**")
            active_config = recommendation.get("active_config")
            if not isinstance(active_config, dict):
                active_config = st.session_state.trader.get_current_config()
            rule_defaults, confirm_rule_review_required = _manual_buy_confirmation_rule_defaults(
                snapshot_for_btn, recommendation, active_config, confirm_date.strftime('%Y-%m-%d'))
            rule_key = confirm_date.strftime('%Y-%m-%d')
            st.markdown("**매수 당시 전략 설정**")
            st.caption("체결일의 매수 당시 설정을 입력해 주세요. 과거 체결은 현재 추천 설정과 다를 수 있습니다.")
            confirm_entry_mode = st.selectbox(
                "매수 당시 모드", ("SF", "AG"),
                index=1 if rule_defaults["mode"] == "AG" else 0,
                key=f"confirm_entry_mode_{rule_key}")
            confirm_entry_buy_threshold = st.number_input(
                "매수 당시 매수 기준 (%)", value=float(rule_defaults["buy_threshold"]),
                step=0.1, format="%.2f", key=f"confirm_entry_buy_threshold_{rule_key}")
            confirm_entry_sell_threshold = st.number_input(
                "매수 당시 매도 기준 (%)", value=float(rule_defaults["sell_threshold"]),
                step=0.1, format="%.2f", key=f"confirm_entry_sell_threshold_{rule_key}")
            confirm_entry_max_hold_days = st.number_input(
                "매수 당시 최대 보유 거래일", min_value=1,
                value=max(1, int(rule_defaults["max_hold_days"])), step=1,
                key=f"confirm_entry_max_hold_days_{rule_key}")
            confirm_entry_strategy_name = st.text_input(
                "매수 당시 전략 이름", value=str(rule_defaults["strategy_name"]),
                max_chars=120, key=f"confirm_entry_strategy_name_{rule_key}")
            confirm_rules_reviewed = not confirm_rule_review_required
            if confirm_rule_review_required:
                confirm_rules_reviewed = st.checkbox(
                    "선택한 체결일의 매수 당시 전략 설정을 확인했습니다.",
                    key=f"confirm_entry_rules_reviewed_{rule_key}")

            if st.button("✅ 체결 확인 (스냅샷 저장)", key="confirm_buy_btn", use_container_width=True):
                try:
                    entry = _manual_buy_confirmation_entry(
                        trade_date=confirm_date.strftime('%Y-%m-%d'), round_num=int(confirm_round),
                        quantity=int(confirm_shares), price=confirm_price,
                        mode=confirm_entry_mode,
                        rules={"buy_threshold": confirm_entry_buy_threshold,
                               "sell_threshold": confirm_entry_sell_threshold,
                               "max_hold_days": int(confirm_entry_max_hold_days)},
                        strategy_name=confirm_entry_strategy_name,
                        review_required=confirm_rule_review_required, reviewed=confirm_rules_reviewed,
                    )
                    new_snapshot, result = _apply_manual_buy_confirmation(
                        st.session_state.trader, snapshot_for_btn or {}, entry)
                except ValueError as exc:
                    st.error(f"❌ {exc}")
                else:
                    if result == "already_position":
                        st.warning("⚠️ 이미 보유내역 또는 실제 체결 기록에 반영된 회차입니다. 중복 저장하지 않았습니다.")
                    elif result == "already_confirmation":
                        st.warning("⚠️ 같은 체결일의 확인 내용이 이미 저장되어 있습니다. 실제 체결 갱신 결과를 확인해 주세요.")
                    else:
                        saved_message = ("체결 확인 내용을 저장했습니다. 보유내역은 실제 체결 대조 후 갱신됩니다."
                                         if result == "mapping_saved"
                                         else f"{int(confirm_round)}회차 매수 체결이 스냅샷에 저장되었습니다!")
                        st.session_state.positions_snapshot = new_snapshot
                        if st.session_state.get('active_preset'):
                            gh_ok, gh_err = save_preset_snapshot(st.session_state.active_preset, new_snapshot)
                            if gh_ok:
                                st.success(f"✅ {saved_message}")
                            else:
                                st.warning(f"⚠️ GitHub 저장 실패: {gh_err}")
                                st.info("세션에만 저장되었습니다. 영구 저장 결과를 확인해 주세요.")
                        else:
                            st.success(f"✅ {saved_message} (현재 세션)")
                        st.session_state.trader.clear_cache()
                        st.rerun()

    with col2:
        st.subheader("🔴 매도 추천")
        
        # 디버깅: 모든 포지션의 매도 조건 확인 정보 표시
        if 'sell_debug_info' in recommendation and recommendation['sell_debug_info']:
            with st.expander("🔍 매도 조건 확인 (디버깅)", expanded=False):
                st.write(f"**보유 포지션 {len(recommendation['sell_debug_info'])}개 확인**")
                for debug_info in recommendation['sell_debug_info']:
                    mode_name = "안전모드" if debug_info['mode'] == 'SF' else "공세모드" if debug_info['mode'] == 'AG' else "N/A"
                    mode_color = "#28A745" if debug_info['mode'] == 'SF' else "#FF8C00" if debug_info['mode'] == 'AG' else "#6c757d"
                    
                    # 매도 여부에 따른 아이콘
                    sell_icon = "✅" if debug_info['will_sell'] else "⏳"
                    sell_status = "매도 추천" if debug_info['will_sell'] else "보유 중"
                    
                    st.markdown(f"---")
                    st.markdown(f"**{sell_icon} {debug_info['round']}회차** - {sell_status}")
                    st.markdown(f"- **매수일**: {debug_info['buy_date']}")
                    st.markdown(f"- **모드**: <span style='color: {mode_color}; font-weight: bold;'>{debug_info['mode']} ({mode_name})</span>", unsafe_allow_html=True)
                    st.markdown(f"- **매수가**: \\${debug_info['buy_price']:.2f}")
                    st.markdown(f"- **매도목표가**: \\${debug_info['target_sell_price']:.2f}")
                    st.markdown(f"- **현재 종가**: \\${debug_info['current_close']:.2f}")
                    
                    # 목표가 도달 여부
                    if debug_info['meets_target_price']:
                        st.success(f"✅ 목표가 도달: \\${debug_info['current_close']:.2f} >= \\${debug_info['target_sell_price']:.2f}")
                    else:
                        price_diff = debug_info['target_sell_price'] - debug_info['current_close']
                        price_diff_pct = (price_diff / debug_info['current_close']) * 100
                        st.info(f"⏳ 목표가 미도달: \\${debug_info['current_close']:.2f} < \\${debug_info['target_sell_price']:.2f} (차이: \\${price_diff:.2f}, {price_diff_pct:+.2f}%)")
                    
                    # 손절예정일 확인
                    if debug_info['meets_stop_loss_date']:
                        st.error(f"⚠️ 손절예정일 경과: {debug_info['current_date']} >= {debug_info['stop_loss_date']}")
                    else:
                        st.info(f"📅 손절예정일: {debug_info['stop_loss_date']} (현재: {debug_info['current_date']})")
                    
                    st.markdown(f"- **보유기간**: {debug_info['hold_days']}일 / 최대 {debug_info['max_hold_days']}일")
                    
                    if debug_info['will_sell']:
                        st.success(f"**매도 사유**: {debug_info['sell_reason']}")
        
        # 매도 추천 리스트 표시 (모든 보유 포지션)
        if recommendation['sell_recommendations']:
            st.info(f"📋 매도 추천: {len(recommendation['sell_recommendations'])}건")
            st.caption("💡 매수추천 수량과 다르면 포지션 수정으로 실제 체결 수량을 반영해주세요.")
            
            for sell_info in recommendation['sell_recommendations']:
                pos = sell_info['position']
                buy_date = pos.get('buy_date')
                if isinstance(buy_date, pd.Timestamp):
                    buy_date_str = buy_date.strftime('%Y-%m-%d')
                    buy_date_dt = buy_date.to_pydatetime() if hasattr(buy_date, 'to_pydatetime') else datetime.combine(buy_date.date(), datetime.min.time())
                elif isinstance(buy_date, datetime):
                    buy_date_str = buy_date.strftime('%Y-%m-%d')
                    buy_date_dt = buy_date
                elif hasattr(buy_date, "strftime"):
                    buy_date_str = buy_date.strftime('%Y-%m-%d')
                    buy_date_dt = buy_date
                else:
                    buy_date_str = str(buy_date) if buy_date else "-"
                    buy_date_dt = None
                
                buy_price = pos.get('buy_price')
                buy_price_text = f"\\${buy_price:.2f}" if isinstance(buy_price, (int, float)) else "-"
                mode = pos.get('mode', 'SF')
                mode_name = "안전모드" if mode == "SF" else "공세모드"
                
                # 손절 예정일 계산
                config = st.session_state.trader.get_position_config(pos)
                stop_loss_date = ""
                kmw2_selected = st.session_state.get("active_preset") == "KMW2"
                if buy_date_dt:
                    if kmw2_selected:
                        if sell_info.get("order_type") == "MOC" and recommendation.get("basis_date"):
                            moc_date = st.session_state.trader.get_trading_date_after(recommendation["basis_date"], 1)
                        else:
                            moc_date = st.session_state.trader.get_trading_date_after(buy_date_dt, config["max_hold_days"])
                        stop_loss_date = moc_date.date().isoformat()
                    else:
                        stop_loss_date = st.session_state.trader.calculate_stop_loss_date(buy_date_dt, config['max_hold_days'])
                
                # 매도 목표가 계산
                target_sell_price = st.session_state.trader.calculate_position_sell_price(pos)
                current_price = recommendation['soxl_current_price']
                price_diff = target_sell_price - current_price
                price_diff_pct = (price_diff / current_price) * 100
                
                # 레이아웃: 좌측 주요 정보, 우측 매수 정보
                col1, col2 = st.columns([3, 2])
                with col1:
                    # 매도 수량을 정수로 명시적 변환 (소수점 처리)
                    sell_shares = int(pos['shares']) if isinstance(pos['shares'], (int, float)) else pos['shares']
                    
                    # 해당 회차의 비중(%) 가져오기
                    pos_split_ratios = config.get("split_ratios", [])
                    pos_ratio_pct = pos_split_ratios[pos['round'] - 1] * 100 if pos['round'] <= len(pos_split_ratios) else 0
                    
                    if sell_info.get("order_type") == "MOC":
                        st.warning(f"📦 {pos['round']}회차(비중 {pos_ratio_pct:.1f}%): {sell_shares}주 · MOC 종가 시장가")
                    else:
                        st.warning(f"📦 {pos['round']}회차(비중 {pos_ratio_pct:.1f}%): {sell_shares}주 (목표가 \\${target_sell_price:.2f}, 현재 \\${current_price:.2f}, 목표까지 {price_diff_pct:+.1f}%)")
                    
                    # 모드 색상 설정 (AG: 주황색, SF: 초록색)
                    mode_color = "#FF8C00" if mode == "AG" else "#28A745"  # 주황색 또는 초록색
                    mode_text = f'<span style="color: {mode_color}; font-weight: bold;">모드: {mode} ({mode_name})</span>'
                    # 손절예정일 빨간색으로 표시 (날짜까지 포함)
                    stop_loss_display = stop_loss_date if stop_loss_date else "-"
                    stop_loss_label = "MOC 예정일 (미국)" if kmw2_selected else "손절예정일"
                    stop_loss_text = f'<span style="color: #DC3545; font-weight: bold;">{stop_loss_label}: {stop_loss_display}</span>'
                    st.markdown(f"{mode_text} • {stop_loss_text}", unsafe_allow_html=True)
                    # 손절예정일 도달 시 주의 문구
                    if sell_info.get('will_sell', False) and '손절예정일' in sell_info.get('reason', ''):
                        st.error("⚠️ **손절예정일입니다.** 당일 매도가 필요합니다.")
                with col2:
                    st.caption(f"매수체결일: {buy_date_str}")
                    st.caption(f"매수가: {buy_price_text}")
        
        # 매도 추천 리스트가 비어있고 보유 포지션도 없으면 안내
        if not recommendation.get('sell_recommendations') and not st.session_state.trader.positions:
            st.info("🟡 매도 추천 없음")
    
    # 포트폴리오 현황
    st.subheader("💼 포트폴리오 현황")
    
    portfolio = recommendation['portfolio']
    mdd_records = _build_portfolio_mdd_records(
        sim_result,
        portfolio,
        st.session_state.get('positions_snapshot', {}),
        recommendation.get('date', ''),
        st.session_state.trader.positions,
    )
    mdd_info = st.session_state.trader.calculate_mdd(mdd_records)
    mdd_percent = float(mdd_info.get('mdd_percent', 0.0) or 0.0)
    max_mdd_info = _snapshot_max_mdd(st.session_state.get('positions_snapshot', {}))
    if st.session_state.get('active_preset') and not broker_only:
        updated_snapshot, max_mdd_info, max_mdd_changed = _record_snapshot_max_mdd(
            st.session_state.active_preset,
            st.session_state.get('positions_snapshot', {}),
            mdd_info,
            recommendation.get('soxl_current_price'),
        )
        if max_mdd_changed:
            st.session_state.positions_snapshot = updated_snapshot
            ok, err = save_preset_snapshot(st.session_state.active_preset, updated_snapshot)
            st.session_state._gh_save_result = (ok, err)
    total_shares = sum(p.get('shares', 0) for p in st.session_state.trader.positions)
    
    col1, col2, col3, col4, col5, col6 = st.columns(6)
    
    with col1:
        st.metric("📦 보유 포지션", f"{portfolio['positions_count']}개")
    
    with col2:
        st.metric("📊 총 보유 주식수", f"{total_shares:,}주")
    
    with col3:
        st.metric("💰 투자원금", f"${portfolio['total_invested']:,.0f}")
    
    with col4:
        unrealized_pnl_rate = (portfolio['unrealized_pnl']/portfolio['total_invested']*100) if portfolio['total_invested'] > 0 else 0
        st.metric(
            "📈 평가손익", 
            f"${portfolio['unrealized_pnl']:,.0f}",
            f"{unrealized_pnl_rate:+.2f}%"
        )
    
    with col5:
        st.metric("💵 총 자산", f"${portfolio['total_portfolio_value']:,.0f}", f"MDD {mdd_percent:.2f}%")
    
    with col6:
        max_mdd_percent = float((max_mdd_info or {}).get("percent", 0.0) or 0.0)
        max_mdd_date = (max_mdd_info or {}).get("date", "")
        st.metric("📉 최고 MDD", f"{max_mdd_percent:.2f}%" if max_mdd_percent > 0 else "-", max_mdd_date or None)

    # 보유 포지션 상세
    if st.session_state.trader.positions:
        st.subheader("📊 보유 포지션 상세")
        
        positions_data = []
        for pos in st.session_state.trader.positions:
            # 테스트 날짜 오버라이드 고려
            today_for_hold_days = st.session_state.trader.get_today_date()
            if st.session_state.trader and st.session_state.trader.test_today_override:
                today_for_hold_days = datetime.strptime(st.session_state.trader.test_today_override, '%Y-%m-%d')
            hold_days = st.session_state.trader.count_trading_days(
                pos['buy_date'], today_for_hold_days
            )
            current_value = pos['shares'] * recommendation['soxl_current_price']
            pnl = current_value - pos['amount']
            pnl_rate = (pnl / pos['amount']) * 100
            
            # 매수체결일 포맷팅
            buy_date = pos['buy_date']
            if isinstance(buy_date, pd.Timestamp):
                buy_date_str = buy_date.strftime('%Y-%m-%d')
            elif isinstance(buy_date, datetime):
                buy_date_str = buy_date.strftime('%Y-%m-%d')
            else:
                buy_date_str = str(buy_date)
            
            # 모드 정보
            mode = pos.get('mode', 'SF')
            mode_name = "안전모드(SF)" if mode == "SF" else "공세모드(AG)"
            
            # 매도 목표가 계산
            target_sell_price = st.session_state.trader.calculate_position_sell_price(pos)
            
            positions_data.append({
                "회차": pos['round'],
                "매수체결일": buy_date_str,
                "모드": mode_name,
                "주식수": pos['shares'],
                "매수가": f"${pos['buy_price']:.2f}",
                "매도목표가": f"${target_sell_price:.2f}",
                "보유일": f"{hold_days}일",
                "평가금액": f"${current_value:,.0f}",
                "손익": f"${pnl:,.0f}",
                "수익률": f"{pnl_rate:+.2f}%"
            })
        
        df_positions = pd.DataFrame(positions_data)
        st.dataframe(df_positions, use_container_width=True)
        
        # 포지션 수정 섹션
        st.subheader("✏️ 포지션 수정")
        st.caption("💡 실제 주문 수량이 추천과 다를 경우 수정하세요")
        
        # 수정할 포지션 선택 (인덱스 기반, 매수일과 회차로 구분)
        if st.session_state.trader.positions:
            position_options = []
            for idx, pos in enumerate(st.session_state.trader.positions):
                buy_date_str = pos['buy_date'].strftime('%Y-%m-%d') if isinstance(pos['buy_date'], (datetime, pd.Timestamp)) else str(pos['buy_date'])
                position_label = f"{pos['round']}회차 - {buy_date_str} - {pos['shares']}주 @ ${pos['buy_price']:.2f}"
                position_options.append((idx, position_label))
            
            if position_options:
                selected_option = st.selectbox(
                    "수정할 포지션 선택",
                    options=range(len(position_options)),
                    format_func=lambda x: position_options[x][1],
                    key="position_edit_select"
                )
                selected_position_index = selected_option
                selected_position = st.session_state.trader.positions[selected_position_index]
            
            if selected_position:
                col1, col2 = st.columns(2)
                
                with col1:
                    st.info(f"**현재 정보**")
                    buy_date_str = selected_position['buy_date'].strftime('%Y-%m-%d') if isinstance(selected_position['buy_date'], (datetime, pd.Timestamp)) else str(selected_position['buy_date'])
                    st.write(f"회차: {selected_position['round']}회차")
                    st.write(f"매수일: {buy_date_str}")
                    st.write(f"주식수: {selected_position['shares']}주")
                    st.write(f"매수가: ${selected_position['buy_price']:.2f}")
                    st.write(f"투자금액: ${selected_position['amount']:,.0f}")
                
                with col2:
                    st.info(f"**수정 정보**")
                    new_shares = st.number_input(
                        "주식수",
                        min_value=1,
                        value=int(selected_position['shares']),
                        step=1,
                        key=f"edit_shares_{selected_position_index}"
                    )
                    new_buy_price = st.number_input(
                        "매수가 ($)",
                        min_value=0.01,
                        value=float(selected_position['buy_price']),
                        step=0.01,
                        format="%.2f",
                        key=f"edit_price_{selected_position_index}"
                    )
                    new_amount = new_shares * new_buy_price
                    st.write(f"**새 투자금액: ${new_amount:,.0f}**")
                    
                    # 차액 계산
                    amount_diff = selected_position['amount'] - new_amount
                    if amount_diff > 0:
                        st.success(f"예수금 증가: ${amount_diff:,.0f}")
                    elif amount_diff < 0:
                        st.warning(f"예수금 감소: ${abs(amount_diff):,.0f}")
                    else:
                        st.info("변동 없음")
                
                # 수정 버튼
                if st.button("✅ 포지션 수정", key=f"apply_edit_{selected_position_index}", use_container_width=True):
                    success = st.session_state.trader.update_position(
                        selected_position_index,
                        new_shares,
                        new_buy_price
                    )
                    if success:
                        # 수정된 포지션 정보를 session_state에 저장 (시뮬레이션 후 복원용)
                        if 'position_edits' not in st.session_state:
                            st.session_state.position_edits = {}
                        
                        # 현재 포지션의 고유 식별자 생성 (회차 + 매수일만 사용, 매가는 제외)
                        buy_date_str = selected_position['buy_date'].strftime('%Y-%m-%d') if isinstance(selected_position['buy_date'], (datetime, pd.Timestamp)) else str(selected_position['buy_date'])
                        position_key = f"{selected_position['round']}_{buy_date_str}"
                        st.session_state.position_edits[position_key] = {
                            'shares': new_shares,
                            'buy_price': new_buy_price
                        }
                        
                        # 스냅샷을 trader.positions 기준으로 재구성 후 GitHub에 영구 저장 (실제 체결 수량 반영)
                        current_snapshot = _build_snapshot_from_positions(
                            st.session_state.trader,
                            st.session_state.get('positions_snapshot', {}) or {},
                            include_runtime_state=True,
                            preserve_saved_positions=False,
                        )
                        current_snapshot.pop('manual_cash_lock', None)
                        st.session_state.positions_snapshot = current_snapshot
                        gh_ok = True
                        if st.session_state.get('active_preset'):
                            gh_ok, _ = save_preset_snapshot(st.session_state.active_preset, current_snapshot)
                        
                        st.success(f"✅ {selected_position['round']}회차 포지션이 수정되었습니다!")
                        if not gh_ok:
                            st.warning("⚠️ GitHub 저장 실패. Secrets에 GITHUB_TOKEN을 확인해주세요.")
                        st.session_state.trader.clear_cache()  # 캐시 초기화
                        st.rerun()
                    else:
                        st.error("❌ 포지션 수정 실패: 예수금이 부족합니다.")

def show_portfolio():
    """포트폴리오 페이지"""
    st.header("💼 포트폴리오 현황")
    if _atr70_r2_ui_selected():
        show_atr70_r2_recommendation(st.session_state.get("positions_snapshot") or {})
        return
    
    if not st.session_state.trader:
        st.error("시스템이 초기화되지 않았습니다.")
        return
    
    # 시뮬레이션 실행 - 투자시작일 기준으로 재계산
    # 테스트 날짜 오버라이드 고려
    today_for_calc = st.session_state.trader.get_today_date()
    if st.session_state.trader and st.session_state.trader.test_today_override:
        today_for_calc = datetime.strptime(st.session_state.trader.test_today_override, '%Y-%m-%d')
    start_date = st.session_state.session_start_date or (today_for_calc - timedelta(days=365)).strftime('%Y-%m-%d')
    
    with st.spinner('포트폴리오 현황 계산 중...'):
        # 캐시 클리어하여 항상 최신 상태로 시뮬레이션
        st.session_state.trader.clear_cache()
        
        # 디버깅: 최신 거래일 확인
        latest_trading_day = st.session_state.trader.get_latest_trading_day()
        st.info(f"🔄 포트폴리오 시뮬레이션 범위: {start_date} ~ {latest_trading_day.strftime('%Y-%m-%d')}")
        
        # 스냅샷 있으면 스냅샷 기반 시뮬레이션 (스냅샷에 없는 회차 생성 안 함)
        snapshot = st.session_state.get('positions_snapshot', {})
        if snapshot:
            sim_result = st.session_state.trader.simulate_from_snapshot_to_today(snapshot, start_date, quiet=True)
        else:
            sim_result = st.session_state.trader.simulate_from_start_to_today(start_date, quiet=True)
            
        if "error" in sim_result:
            st.error(f"시뮬레이션 실패: {sim_result['error']}")
            return
            
        # 스냅샷 수량을 포지션에 명시 적용 (매도추천 리스트 수량이 스냅샷과 일치하도록)
        if snapshot:
            for pos in st.session_state.trader.positions:
                buy_date_str = pos['buy_date'].strftime('%Y-%m-%d') if isinstance(pos['buy_date'], (datetime, pd.Timestamp)) else str(pos['buy_date'])
                snap_key = f"{pos['round']}_{buy_date_str}"
                saved = snapshot.get(snap_key)
                if not saved:
                    for sk, sv in snapshot.items():
                        if sk.endswith(f"_{buy_date_str}"):
                            saved = sv
                            break
                if saved:
                    pos['shares'] = int(saved['shares'])
                    pos['buy_price'] = float(saved['buy_price'])
                    pos['amount'] = pos['shares'] * pos['buy_price']
                    
        # 시뮬레이션 후 수동 편집 포지션 복원 (세션 유지 중인 편집 상태)
        if 'position_edits' in st.session_state and st.session_state.position_edits:
            for pos_idx, pos in enumerate(st.session_state.trader.positions):
                buy_date_str = pos['buy_date'].strftime('%Y-%m-%d') if isinstance(pos['buy_date'], (datetime, pd.Timestamp)) else str(pos['buy_date'])
                
                for position_key, edit_info in st.session_state.position_edits.items():
                    key_parts = position_key.split('_')
                    if len(key_parts) >= 2:
                        key_round = int(key_parts[0])
                        key_date = key_parts[1]
                        
                        if pos['round'] == key_round and buy_date_str == key_date:
                            st.session_state.trader.update_position(
                                pos_idx,
                                edit_info['shares'],
                                edit_info['buy_price']
                            )
                            break
    
    # 포트폴리오 요약
    total_shares = sum(p.get("shares", 0) for p in st.session_state.trader.positions)
    col1, col2, col3, col4, col5 = st.columns(5)
    
    with col1:
        st.metric("💰 초기자본", f"${st.session_state.initial_capital:,.0f}")
    
    with col2:
        total_invested = sum([pos["amount"] for pos in st.session_state.trader.positions])
        st.metric("💵 투자원금", f"${total_invested:,.0f}")
    
    with col3:
        st.metric("📊 총 보유 주식수", f"{total_shares:,}주")
    
    with col4:
        st.metric("💵 현금잔고", f"${st.session_state.trader.available_cash:,.0f}")
    
    with col5:
        # SOXL 현재가 가져오기
        soxl_data = st.session_state.trader.get_stock_data("SOXL", "1mo")
        if soxl_data is not None and len(soxl_data) > 0:
            current_price = soxl_data.iloc[-1]['Close']
            total_position_value = sum([pos["shares"] * current_price for pos in st.session_state.trader.positions])
            total_assets = st.session_state.trader.available_cash + total_position_value
            total_return = ((total_assets - st.session_state.initial_capital) / st.session_state.initial_capital) * 100
            
            st.metric(
                "📈 총 수익률",
                f"{total_return:+.2f}%",
                f"${total_assets - st.session_state.initial_capital:+.0f}"
            )
    
    # 보유 포지션
    if st.session_state.trader.positions:
        st.subheader("📦 보유 포지션")
        
        positions_data = []
        for pos in st.session_state.trader.positions:
            # 테스트 날짜 오버라이드 고려
            today_for_hold_days = st.session_state.trader.get_today_date()
            if st.session_state.trader and st.session_state.trader.test_today_override:
                today_for_hold_days = datetime.strptime(st.session_state.trader.test_today_override, '%Y-%m-%d')
            hold_days = st.session_state.trader.count_trading_days(
                pos['buy_date'], today_for_hold_days
            )
            current_value = pos['shares'] * current_price if 'current_price' in locals() else pos['amount']
            pnl = current_value - pos['amount']
            pnl_rate = (pnl / pos['amount']) * 100
            
            positions_data.append({
                "회차": pos['round'],
                "매수일": pos['buy_date'].strftime('%Y-%m-%d'),
                "주식수": pos['shares'],
                "매수가": f"${pos['buy_price']:.2f}",
                "보유일": f"{hold_days}일",
                "현재가": f"${current_price:.2f}" if 'current_price' in locals() else "N/A",
                "평가금액": f"${current_value:,.0f}",
                "손익": f"${pnl:,.0f}",
                "수익률": f"{pnl_rate:+.2f}%",
                "모드": pos.get('mode', 'N/A')
            })
        
        df_positions = pd.DataFrame(positions_data)
        # 모바일에서 더 나은 표시를 위해 컬럼 너비 조정
        st.dataframe(
            df_positions, 
            use_container_width=True,
            hide_index=True
        )
        
        # 포지션별 수익률 차트 - 모바일 최적화
        if len(positions_data) > 1:
            fig = px.bar(
                df_positions, 
                x='회차', 
                y='수익률',
                title='포지션별 수익률',
                color='수익률',
                color_continuous_scale=['red', 'yellow', 'green']
            )
            fig.update_layout(
                yaxis_title="수익률 (%)",
                height=400  # 모바일에서 적절한 높이
            )
            st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("현재 보유 포지션이 없습니다.")
    
    # 자산 구성 비율
    if st.session_state.trader.positions and 'current_price' in locals():
        st.subheader("📊 자산 구성")
        
        total_position_value = sum([pos["shares"] * current_price for pos in st.session_state.trader.positions])
        total_assets = st.session_state.trader.available_cash + total_position_value
        
        # 파이 차트 데이터
        labels = ['현금', '주식']
        values = [st.session_state.trader.available_cash, total_position_value]
        colors = ['#FFA500', '#32CD32']
        
        fig = go.Figure(data=[go.Pie(labels=labels, values=values, marker_colors=colors)])
        fig.update_layout(title="자산 구성 비율")
        st.plotly_chart(fig, use_container_width=True)

def show_backtest():
    """백테스팅 페이지"""
    st.header("📈 백테스팅")
    if _atr70_r2_ui_selected():
        st.info("아래 백테스트는 기존 동파법·정배열 설정의 연구 화면입니다. 반반매매 (ATR70-R2) 성과를 계산하지 않습니다.")
    
    if not st.session_state.trader:
        st.error("시스템이 초기화되지 않았습니다.")
        return
    
    # 백테스팅 설정
    col1, col2 = st.columns(2)
    
    # 세션 상태 초기화
    if 'backtest_start_date' not in st.session_state:
        st.session_state.backtest_start_date = datetime.now() - timedelta(days=365)
    if 'backtest_end_date' not in st.session_state:
        st.session_state.backtest_end_date = datetime.now()
    
    with col1:
        start_date = st.date_input(
            "시작 날짜",
            value=st.session_state.backtest_start_date,
            min_value=datetime(2011, 1, 1),
            max_value=datetime.now(),
            key="backtest_start_date_input"
        )
        if start_date != st.session_state.backtest_start_date:
            st.session_state.backtest_start_date = start_date
    
    with col2:
        end_date = st.date_input(
            "종료 날짜",
            value=st.session_state.backtest_end_date,
            max_value=datetime.now(),
            key="backtest_end_date_input"
        )
        if end_date != st.session_state.backtest_end_date:
            st.session_state.backtest_end_date = end_date
    
    # 백테스팅 실행
    if st.button("🚀 백테스팅 실행", use_container_width=True):
        # 백테스팅 탭을 활성화하도록 플래그 설정
        st.session_state.active_tab = 1  # 백테스팅 탭 인덱스
        
        with st.spinner('백테스팅 실행 중...'):
            backtest_result = st.session_state.trader.run_backtest(
                start_date.strftime('%Y-%m-%d'),
                end_date.strftime('%Y-%m-%d')
            )
        
        if "error" in backtest_result:
            st.session_state.backtest_result = None
            st.session_state.backtest_error = backtest_result['error']
        else:
            # 결과를 session_state에 저장 (페이지 새로고침 후에도 유지)
            st.session_state.backtest_result = backtest_result
            st.session_state.backtest_error = None
            st.session_state.backtest_start_date_saved = start_date.strftime('%Y-%m-%d')
            st.session_state.backtest_end_date_saved = end_date.strftime('%Y-%m-%d')
        
        # 페이지 새로고침 없이 결과 표시를 위해 rerun 호출하지 않음
        # (버튼 클릭 시 자동으로 페이지가 새로고침됨)
    
    # 에러 표시
    if 'backtest_error' in st.session_state and st.session_state.backtest_error:
        st.error(f"백테스팅 실패: {st.session_state.backtest_error}")
    
    # 백테스팅 결과 표시
    if 'backtest_result' in st.session_state and st.session_state.backtest_result:
        backtest_result = st.session_state.backtest_result
        
        # 결과 표시
        st.success("✅ 백테스팅 완료!")
        
        # 요약 결과
        col1, col2, col3, col4 = st.columns(4)
        
        with col1:
            st.metric("💰 초기자본", f"${backtest_result['initial_capital']:,.0f}")
        
        with col2:
            st.metric("💰 최종자산", f"${backtest_result['final_value']:,.0f}")
        
        with col3:
            st.metric("📈 총수익률", f"{backtest_result['total_return']:+.2f}%")
        
        with col4:
            st.metric("📦 최종포지션", f"{backtest_result['final_positions']}개")
        
        # MDD 계산
        mdd_info = st.session_state.trader.calculate_mdd(backtest_result['daily_records'])
        
        st.subheader("⚠️ 리스크 지표")
        col1, col2, col3 = st.columns(3)
        
        with col1:
            st.metric("📉 MDD", f"{mdd_info.get('mdd_percent', 0.0):.2f}%")
        
        with col2:
            st.metric("📅 MDD 발생일", mdd_info.get('mdd_date', ''))
        
        with col3:
            st.metric("💰 최저자산", f"${mdd_info.get('mdd_value', 0.0):,.0f}")
        
        # 자산 변화 차트
        if backtest_result['daily_records']:
            st.subheader("📊 자산 변화")
            
            df_backtest = pd.DataFrame(backtest_result['daily_records'])
            
            # 날짜 파싱 - ISO 형식 (YYYY-MM-DD)으로 간단하게 처리
            df_backtest['date'] = pd.to_datetime(df_backtest['date'], errors='coerce')
            
            fig = go.Figure()
            fig.add_trace(go.Scatter(
                x=df_backtest['date'],
                y=df_backtest['total_assets'],
                mode='lines',
                name='총 자산',
                line=dict(color='blue', width=2)
            ))
            
            fig.update_layout(
                title="자산 변화 추이",
                xaxis_title="날짜",
                yaxis_title="자산 ($)",
                hovermode='x unified'
            )
            
            st.plotly_chart(fig, use_container_width=True)
            
            # 상세 거래 내역
            st.subheader("📋 상세 거래 내역")
            
            # 매수/매도 내역만 필터링
            df_trades = df_backtest[
                (df_backtest['buy_executed_price'] > 0) | 
                (df_backtest['sell_executed_price'] > 0)
            ].copy()
            
            if not df_trades.empty:
                # 필요한 컬럼만 선택
                display_columns = [
                    'date', 'week', 'rsi', 'mode', 'current_round',
                    'buy_executed_price', 'buy_quantity', 'buy_amount',
                    'sell_executed_price', 'realized_pnl'
                ]
                
                df_display = df_trades[display_columns].copy()
                df_display.columns = [
                    '날짜', '주차', 'RSI', '모드', '회차',
                    '매수가', '수량', '매수금액',
                    '매도가', '실현손익'
                ]
                
                # 날짜 컬럼을 문자열로 변환하여 표시
                df_display['날짜'] = df_display['날짜'].apply(lambda x: x.strftime('%Y-%m-%d') if pd.notna(x) else '')
                
                # 숫자 포맷팅
                for col in ['매수가', '매도가']:
                    df_display[col] = df_display[col].apply(lambda x: f"${x:.2f}" if x > 0 else "")
                
                for col in ['매수금액', '실현손익']:
                    df_display[col] = df_display[col].apply(lambda x: f"${x:,.0f}" if x != 0 else "")
                
                st.dataframe(df_display, use_container_width=True)
            else:
                st.info("거래 내역이 없습니다.")
        
        # 엑셀 다운로드
        if st.button("📥 엑셀 파일 생성", key="generate_excel"):
            with st.spinner('엑셀 파일 생성 중...'):
                # 임시 파일명 생성
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                temp_filename = f"SOXL_백테스팅_{backtest_result['start_date']}_{timestamp}.xlsx"
                
                # 엑셀 파일 생성
                result_filename = st.session_state.trader.export_backtest_to_excel(backtest_result, temp_filename)
                
                if result_filename and os.path.exists(result_filename):
                    # 파일을 메모리로 읽기
                    with open(result_filename, 'rb') as f:
                        excel_data = f.read()
                    
                    # 임시 파일 삭제
                    try:
                        os.remove(result_filename)
                    except:
                        pass
                    
                    # 다운로드 버튼 표시
                    st.download_button(
                        label="💾 엑셀 파일 다운로드",
                        data=excel_data,
                        file_name=f"SOXL_백테스팅_{backtest_result['start_date']}_{timestamp}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        key="download_excel"
                    )
                    st.success("✅ 엑셀 파일이 준비되었습니다. 위 버튼을 클릭하여 다운로드하세요.")
                else:
                    st.error("❌ 엑셀 파일 생성에 실패했습니다.")

def show_advanced_settings():
    """고급 설정 페이지"""
    st.header("⚙️ 고급 설정")
    if _atr70_r2_ui_selected():
        st.info("반반매매 (ATR70-R2)의 진입·청산·배분 규칙은 혼합 전략에서 관리합니다. 기존 동파법 설정과 보유내역 편집은 전환 대기·운용 중 사용하지 않습니다.")
        return
    
    if not st.session_state.trader:
        st.error("시스템이 초기화되지 않았습니다.")
        return
    
    # RSI 참조 데이터 관리
    st.subheader("📊 RSI 참조 데이터")
    
    col1, col2 = st.columns(2)
    
    with col1:
        if st.button("🔄 RSI 데이터 업데이트"):
            with st.spinner('RSI 데이터 업데이트 중...'):
                success = st.session_state.trader.update_rsi_reference_file()
                if success:
                    st.success("✅ RSI 데이터 업데이트 완료")
                else:
                    st.error("❌ RSI 데이터 업데이트 실패")
    
    with col2:
        if st.button("📋 RSI 데이터 상태 확인"):
            with st.spinner('RSI 데이터 상태 확인 중...'):
                is_up_to_date = st.session_state.trader.check_and_update_rsi_data()
                if is_up_to_date:
                    st.success("✅ RSI 데이터가 최신 상태입니다")
                else:
                    st.warning("⚠️ RSI 데이터 업데이트가 필요합니다")
    
    # 모드 설정 확인 및 수정
    st.subheader("🎯 모드 설정")
    
    # 기본값 정의
    default_sf_config = {
        "buy_threshold": 3.5,
        "sell_threshold": 1.1,
        "max_hold_days": 35,
        "split_count": 7,
        "split_ratios": [0.049, 0.127, 0.230, 0.257, 0.028, 0.169, 0.140]
    }
    
    default_ag_config = {
        "buy_threshold": 3.6,
        "sell_threshold": 3.5,
        "max_hold_days": 7,
        "split_count": 8,
        "split_ratios": [0.062, 0.134, 0.118, 0.148, 0.150, 0.182, 0.186, 0.020]
    }
    
    # session_state에 파라미터 저장 (초기화)
    if 'sf_config' not in st.session_state:
        st.session_state.sf_config = default_sf_config.copy()
    if 'ag_config' not in st.session_state:
        st.session_state.ag_config = default_ag_config.copy()
    
    col1, col2 = st.columns(2)
    
    with col1:
        st.subheader("SF 모드 (안전모드)")
        
        # SF 모드 파라미터 편집
        sf_config = st.session_state.sf_config
        
        sf_buy_threshold = st.number_input(
            "매수 임계값 (%)",
            min_value=0.0,
            max_value=10.0,
            value=float(sf_config.get("buy_threshold", 3.5)),
            step=0.1,
            key="sf_buy_threshold"
        )
        
        sf_sell_threshold = st.number_input(
            "매도 임계값 (%)",
            min_value=0.0,
            max_value=10.0,
            value=float(sf_config.get("sell_threshold", 1.1)),
            step=0.1,
            key="sf_sell_threshold"
        )
        
        sf_max_hold_days = st.number_input(
            "최대 보유일수",
            min_value=1,
            max_value=365,
            value=int(sf_config.get("max_hold_days", 30)),
            step=1,
            key="sf_max_hold_days"
        )
        
        sf_split_count = st.number_input(
            "분할매수 횟수",
            min_value=1,
            max_value=20,
            value=int(sf_config.get("split_count", 7)),
            step=1,
            key="sf_split_count"
        )
        
        # 분할 비율 입력
        st.write("**분할 비율:**")
        sf_split_ratios = []
        split_count = int(sf_split_count)
        
        # 기존 비율이 있으면 사용, 없으면 기본값
        existing_ratios = sf_config.get("split_ratios", default_sf_config["split_ratios"])
        
        for i in range(split_count):
            default_ratio = existing_ratios[i] if i < len(existing_ratios) else (1.0 / split_count)
            ratio = st.number_input(
                f"회차 {i+1}",
                min_value=0.0,
                max_value=1.0,
                value=float(default_ratio),
                step=0.001,
                format="%.3f",
                key=f"sf_split_ratio_{i}"
            )
            sf_split_ratios.append(ratio)
        
        # 비율 합이 1이 아니면 경고
        ratio_sum = sum(sf_split_ratios)
        if abs(ratio_sum - 1.0) > 0.01:
            st.warning(f"⚠️ 분할 비율의 합이 {ratio_sum:.3f}입니다. 1.0이 되도록 조정해주세요.")
        
        # 파라미터 변경 감지 및 업데이트
        new_sf_config = {
            "buy_threshold": sf_buy_threshold,
            "sell_threshold": sf_sell_threshold,
            "max_hold_days": sf_max_hold_days,
            "split_count": split_count,
            "split_ratios": sf_split_ratios
        }
        
        # 변경 감지 (딕셔너리 깊은 비교)
        config_changed = (
            new_sf_config["buy_threshold"] != sf_config.get("buy_threshold") or
            new_sf_config["sell_threshold"] != sf_config.get("sell_threshold") or
            new_sf_config["max_hold_days"] != sf_config.get("max_hold_days") or
            new_sf_config["split_count"] != sf_config.get("split_count") or
            len(new_sf_config["split_ratios"]) != len(sf_config.get("split_ratios", [])) or
            any(abs(new_sf_config["split_ratios"][i] - sf_config.get("split_ratios", [])[i]) > 0.0001 
                for i in range(min(len(new_sf_config["split_ratios"]), len(sf_config.get("split_ratios", [])))))
        )
        
        if config_changed:
            st.session_state.sf_config = new_sf_config
            st.session_state.positions_snapshot = {}
            if st.session_state.get('active_preset'):
                save_preset_snapshot(st.session_state.active_preset, {})
            st.session_state.trader = None  # 트레이더 재초기화 필요
            st.rerun()  # 즉시 재실행하여 트레이더 재초기화
    
    with col2:
        st.subheader("AG 모드 (공세모드)")
        
        # AG 모드 파라미터 편집
        ag_config = st.session_state.ag_config
        
        ag_buy_threshold = st.number_input(
            "매수 임계값 (%)",
            min_value=0.0,
            max_value=10.0,
            value=float(ag_config.get("buy_threshold", 3.6)),
            step=0.1,
            key="ag_buy_threshold"
        )
        
        ag_sell_threshold = st.number_input(
            "매도 임계값 (%)",
            min_value=0.0,
            max_value=10.0,
            value=float(ag_config.get("sell_threshold", 3.5)),
            step=0.1,
            key="ag_sell_threshold"
        )
        
        ag_max_hold_days = st.number_input(
            "최대 보유일수",
            min_value=1,
            max_value=365,
            value=int(ag_config.get("max_hold_days", 7)),
            step=1,
            key="ag_max_hold_days"
        )
        
        ag_split_count = st.number_input(
            "분할매수 횟수",
            min_value=1,
            max_value=20,
            value=int(ag_config.get("split_count", 8)),
            step=1,
            key="ag_split_count"
        )
        
        # 분할 비율 입력
        st.write("**분할 비율:**")
        ag_split_ratios = []
        ag_split_count = int(ag_split_count)
        
        # 기존 비율이 있으면 사용, 없으면 기본값
        existing_ag_ratios = ag_config.get("split_ratios", default_ag_config["split_ratios"])
        
        for i in range(ag_split_count):
            default_ratio = existing_ag_ratios[i] if i < len(existing_ag_ratios) else (1.0 / ag_split_count)
            ratio = st.number_input(
                f"회차 {i+1}",
                min_value=0.0,
                max_value=1.0,
                value=float(default_ratio),
                step=0.001,
                format="%.3f",
                key=f"ag_split_ratio_{i}"
            )
            ag_split_ratios.append(ratio)
        
        # 비율 합이 1이 아니면 경고
        ag_ratio_sum = sum(ag_split_ratios)
        if abs(ag_ratio_sum - 1.0) > 0.01:
            st.warning(f"⚠️ 분할 비율의 합이 {ag_ratio_sum:.3f}입니다. 1.0이 되도록 조정해주세요.")
        
        # 파라미터 변경 감지 및 업데이트
        new_ag_config = {
            "buy_threshold": ag_buy_threshold,
            "sell_threshold": ag_sell_threshold,
            "max_hold_days": ag_max_hold_days,
            "split_count": ag_split_count,
            "split_ratios": ag_split_ratios
        }
        
        # 변경 감지 (딕셔너리 깊은 비교)
        ag_config_changed = (
            new_ag_config["buy_threshold"] != ag_config.get("buy_threshold") or
            new_ag_config["sell_threshold"] != ag_config.get("sell_threshold") or
            new_ag_config["max_hold_days"] != ag_config.get("max_hold_days") or
            new_ag_config["split_count"] != ag_config.get("split_count") or
            len(new_ag_config["split_ratios"]) != len(ag_config.get("split_ratios", [])) or
            any(abs(new_ag_config["split_ratios"][i] - ag_config.get("split_ratios", [])[i]) > 0.0001 
                for i in range(min(len(new_ag_config["split_ratios"]), len(ag_config.get("split_ratios", [])))))
        )
        
        if ag_config_changed:
            st.session_state.ag_config = new_ag_config
            st.session_state.positions_snapshot = {}
            if st.session_state.get('active_preset'):
                save_preset_snapshot(st.session_state.active_preset, {})
            st.session_state.trader = None  # 트레이더 재초기화 필요
            st.rerun()  # 즉시 재실행하여 트레이더 재초기화
    
    # 시스템 정보
    st.subheader("ℹ️ 시스템 정보")
    
    # 트레이더가 초기화되지 않은 경우 체크
    if not st.session_state.trader:
        st.warning("⚠️ 시스템이 재초기화 중입니다. 잠시 후 새로고침해주세요.")
        return
    
    col1, col2 = st.columns(2)
    
    with col1:
        st.info(f"💰 초기 투자금: ${st.session_state.initial_capital:,.0f}")
        st.info(f"💵 현재 투자원금: ${st.session_state.trader.current_investment_capital:,.0f}")
        st.caption("💡 투자원금은 10거래일마다 총자산으로 자동 갱신됩니다")
        st.info(f"📅 세션 시작일: {st.session_state.session_start_date}")
        st.info(f"🎯 현재 모드: {st.session_state.trader.current_mode}")
        st.info(f"📦 현재 회차: {st.session_state.trader.current_round}")
    
    with col2:
        latest_trading_day = st.session_state.trader.get_latest_trading_day()
        st.info(f"📅 최근 거래일: {latest_trading_day.strftime('%Y-%m-%d')}")
        st.info(f"💵 현금잔고: ${st.session_state.trader.available_cash:,.0f}")
        st.info(f"📦 보유 포지션: {len(st.session_state.trader.positions)}개")
    
    # 시스템 재시작
    st.subheader("🔄 시스템 관리")
    
    if st.button("🔄 시스템 재시작", type="secondary"):
        st.session_state.positions_snapshot = {}
        if st.session_state.get('active_preset'):
            save_preset_snapshot(st.session_state.active_preset, {})
        st.session_state.trader = None
        st.rerun()

if __name__ == "__main__":
    main()

