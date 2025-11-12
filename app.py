import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, time
from typing import Tuple, List, Optional

import pandas as pd
import streamlit as st

# ----------------------------
# オプション: PDF (fpdf) は未導入でもOK
# ----------------------------
PDF_AVAILABLE = True
try:
    from fpdf import FPDF
except Exception:
    PDF_AVAILABLE = False

# ----------------------------
# UI 基本
# ----------------------------
st.set_page_config(page_title="運行管理アプリ（業種別）", page_icon="🧭", layout="wide")
st.markdown("""
<style>
html, body, [class*="css"]  { font-size: 18px; }
section.main > div { max-width: 1600px; }
.stButton>button{ padding:14px 22px; font-size:20px; border-radius:12px; }
.stTextInput input, .stNumberInput input, .stDateInput input, .stTimeInput input,
.stTextArea textarea, .stSelectbox div[data-baseweb="select"]{ font-size:18px!important; }
[data-testid="stDataFrame"] div[role="gridcell"]{ font-size:18px!important; }
</style>
""", unsafe_allow_html=True)

# --- pills 互換（segmented_control が無い環境でも動く） ---
def ui_choice(label: str, options: List[str], default: Optional[str] = None):
    idx = options.index(default) if (default in options) else 0
    try:
        return st.segmented_control(label, options, default=options[idx])
    except Exception:
        return st.radio(label, options, index=idx, horizontal=True)

# === DataFrame表示の安全ラッパ ===
def to_dataframe_safe(data):
    """pandas.DataFrame / sqlite3.Cursor / list[dict] / list[list] などを確実にDataFrame化"""
    if isinstance(data, pd.DataFrame):
        return data
    desc = getattr(data, "description", None)
    if desc is not None:
        cols = [d[0] if d else "" for d in desc] if desc else None
        try:
            rows = data.fetchall()
        except Exception:
            rows = list(data) if not isinstance(data, (str, bytes)) else [[str(data)]]
        return pd.DataFrame(rows, columns=cols)
    try:
        return pd.DataFrame(data)
    except Exception:
        return pd.DataFrame([])

def show_df(data, *, use_container_width=True):
    st.dataframe(to_dataframe_safe(data), use_container_width=use_container_width)

DB_PATH = "data/runman.db"

# ----------------------------
# DB 基本
# ----------------------------
def get_conn() -> sqlite3.Connection:
    os.makedirs("data", exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

def init_db():
    with closing(get_conn()) as conn, conn:
        # マスター
        conn.execute("""CREATE TABLE IF NOT EXISTS drivers(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, license_no TEXT, phone TEXT, status TEXT DEFAULT 'active'
        );""")
        conn.execute("""CREATE TABLE IF NOT EXISTS vehicles(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plate_no TEXT NOT NULL, vtype TEXT, capacity_kg REAL, fuel_type TEXT,
            odometer_km REAL DEFAULT 0, status TEXT DEFAULT 'active'
        );""")
        # 追加カラム(あればskip)
        def col_missing(t, c):
            return not any(r[1]==c for r in conn.execute(f"PRAGMA table_info({t});").fetchall())
        if col_missing("vehicles", "purchased_at"):
            conn.execute("ALTER TABLE vehicles ADD COLUMN purchased_at TEXT;")
        if col_missing("vehicles", "year_model"):
            conn.execute("ALTER TABLE vehicles ADD COLUMN year_model TEXT;")

        # 共通：トリップ、点検、点呼
        conn.execute("""CREATE TABLE IF NOT EXISTS trips(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trip_date TEXT NOT NULL, driver_id INTEGER NOT NULL, vehicle_id INTEGER NOT NULL,
            origin TEXT, destination TEXT, distance_km REAL, cargo TEXT, fuel_l REAL,
            expenses_yen REAL, notes TEXT,
            FOREIGN KEY(driver_id) REFERENCES drivers(id),
            FOREIGN KEY(vehicle_id) REFERENCES vehicles(id)
        );""")

        conn.execute("""CREATE TABLE IF NOT EXISTS inspections(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL, phase TEXT NOT NULL,        -- 出発前/途中/降車後
            driver_id INTEGER NOT NULL, vehicle_id INTEGER NOT NULL,
            lights_ok INTEGER, tires_ok INTEGER, brakes_ok INTEGER, mirrors_ok INTEGER,
            horn_ok INTEGER, oil_ok INTEGER, coolant_ok INTEGER, leaks_ok INTEGER, docs_ok INTEGER,
            remark TEXT,
            FOREIGN KEY(driver_id) REFERENCES drivers(id),
            FOREIGN KEY(vehicle_id) REFERENCES vehicles(id)
        );""")

        conn.execute("""CREATE TABLE IF NOT EXISTS roll_calls(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            call_time TEXT NOT NULL, driver_id INTEGER NOT NULL, vehicle_id INTEGER,
            call_type TEXT,        -- 業務前 / 業務後
            alcohol_check INTEGER, -- 1=酒気帯びなし, 0=未確認/あり
            health_ok INTEGER, fatigue_ok INTEGER, sleep_ok INTEGER,
            vehicle_status TEXT, route_condition TEXT,
            instruction TEXT, caller_name TEXT, remark TEXT,
            FOREIGN KEY(driver_id) REFERENCES drivers(id),
            FOREIGN KEY(vehicle_id) REFERENCES vehicles(id)
        );""")

        # バス/タクシー
        conn.execute("""CREATE TABLE IF NOT EXISTS bus_trips(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trip_date TEXT, route_name TEXT, driver_id INTEGER, vehicle_id INTEGER,
            origin TEXT, destination TEXT, stops TEXT, passengers INTEGER, revenue_yen REAL
        );""")
        conn.execute("""CREATE TABLE IF NOT EXISTS taxi_trips(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ride_time TEXT, driver_id INTEGER, vehicle_id INTEGER,
            pickup TEXT, dropoff TEXT, distance_km REAL, fare_yen REAL, payment TEXT, customer_name TEXT, notes TEXT
        );""")

        # 管理系
        conn.execute("""CREATE TABLE IF NOT EXISTS managers(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT, role TEXT, last_training_date TEXT, validity_years INTEGER, remind_days_before INTEGER
        );""")

        # 法令リンク
        conn.execute("""CREATE TABLE IF NOT EXISTS law_links(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT, title TEXT, url TEXT, note TEXT
        );""")

        # 点検テンプレ（CSV取込用）
        conn.execute("""CREATE TABLE IF NOT EXISTS inspection_items_master(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            industry TEXT NOT NULL,    -- truck/bus/taxi/common
            section TEXT NOT NULL,     -- 例: 外観/エンジン/運転席
            item_name TEXT NOT NULL,
            detail TEXT,
            importance TEXT DEFAULT 'MID',  -- HIGH/MID/LOW
            freq TEXT DEFAULT 'daily'       -- daily/weekly/monthly
        );""")

def fetch_df(sql: str, params: Tuple = ()) -> pd.DataFrame:
    with closing(get_conn()) as conn:
        return pd.read_sql_query(sql, conn, params=params)

def exec_sql(sql: str, params: Tuple = ()):
    with closing(get_conn()) as conn, conn:
        conn.execute(sql, params)

def exec_many(sql: str, rows: List[Tuple]):
    with closing(get_conn()) as conn, conn:
        conn.executemany(sql, rows)

def now_str(): return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
def today_str(): return date.today().strftime("%Y-%m-%d")
def tstr(t: time) -> str: return t.strftime("%H:%M")

def build_pdf(title: str, headers: List[str], rows: List[List[str]]) -> Optional[bytes]:
    if not PDF_AVAILABLE:
        return None
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    try:
        pdf.add_font('IPA', '', '', uni=True)
        pdf.set_font('IPA', '', 14)
    except Exception:
        pdf.set_font('Arial', '', 14)
    pdf.cell(0, 10, txt=title, ln=1)
    pdf.set_font_size(10)
    colw = [max(18, int(180/len(headers)))] * len(headers)
    for h, w in zip(headers, colw):
        pdf.cell(w, 7, txt=str(h), border=1)
    pdf.ln()
    for r in rows:
        for v, w in zip([str(x) for x in r], colw):
            pdf.cell(w, 6, txt=v[:40], border=1)
        pdf.ln()
    return bytes(pdf.output(dest="S").encode("latin-1"))

# ----------------------------
# 初期化
# ----------------------------
init_db()

# ----------------------------
# 上部：業種選択 & マスター登録
# ----------------------------
st.header("🧭 業種をえらぶ")
industry = ui_choice("業種", ["トラック会社", "バス会社", "タクシー"], default="トラック会社")

drivers_df = fetch_df("SELECT id,name FROM drivers WHERE status!='inactive' ORDER BY name;")
vehicles_df = fetch_df("SELECT id,plate_no FROM vehicles WHERE status!='inactive' ORDER BY plate_no;")
driver_map = {r["name"]: int(r["id"]) for _, r in drivers_df.iterrows()}
vehicle_map = {r["plate_no"]: int(r["id"]) for _, r in vehicles_df.iterrows()}

with st.expander("📌 まずは【ドライバー】【車両】を登録", expanded=True):
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("👷 ドライバー登録")
        nm = st.text_input("氏名（必須）", key="drv_n")
        lic = st.text_input("免許番号（任意）", key="drv_l")
        tel = st.text_input("電話（任意）", key="drv_t")
        if st.button("＋ ドライバー追加", type="primary"):
            if nm.strip():
                exec_sql("INSERT INTO drivers(name,license_no,phone,status) VALUES(?,?,?,'active')",
                         (nm.strip(), lic.strip(), tel.strip()))
                st.success("登録しました"); st.rerun()
            else:
                st.warning("氏名は必須です")
    with c2:
        st.subheader("🚗 車両登録")
        plate = st.text_input("ナンバー（必須）", key="veh_p")
        vtype = st.text_input("車種/タイプ", key="veh_t")
        cap = st.number_input("最大積載(kg)", min_value=0.0, step=100.0, value=0.0, key="veh_c")
        fuel = st.text_input("燃料種", key="veh_f")
        odo = st.number_input("現在オド(km)", min_value=0.0, step=100.0, value=0.0, key="veh_o")
        buy = st.text_input("購入日(任意 YYYY-MM-DD)", key="veh_b")
        year = st.text_input("年式(例:2020)", key="veh_y")
        if st.button("＋ 車両追加", type="primary"):
            if plate.strip():
                exec_sql("""INSERT INTO vehicles(plate_no,vtype,capacity_kg,fuel_type,odometer_km,status,purchased_at,year_model)
                            VALUES(?,?,?,?,?,'active',?,?)""",
                         (plate.strip(), vtype.strip(), cap, fuel.strip(), odo, buy.strip(), year.strip()))
                st.success("登録しました"); st.rerun()
            else:
                st.warning("ナンバーは必須です")

st.divider()

# =========================================================
# 点呼（共通：業務前/業務後）
# =========================================================
st.subheader("📣 点呼記録簿（業務前・業務後）")
d_sel = st.selectbox("ドライバー", ["（選択してください）"] + list(driver_map.keys()))
v_sel = st.selectbox("車両", ["（選択してください）"] + list(vehicle_map.keys()))
driver_id = driver_map.get(d_sel, 0)
vehicle_id = vehicle_map.get(v_sel, 0)
call_type = ui_choice("点呼種別", ["業務前", "業務後"], default="業務前")

st.markdown("#### 🚨 酒気帯び確認（アルコール検知）")
alcohol = st.selectbox("アルコール検知結果", ["未確認", "有", "無"], index=2)
st.markdown("---")

if call_type == "業務前":
    st.markdown("### 🕓 業務前点呼内容")
    health = st.checkbox("疾病・疲労・睡眠不足 なし（体調良好）", True)
    day_chk = st.checkbox("日常点検 実施済み", False)
    fatigue = st.checkbox("眠気・疲労の訴えなし", True)
    others = st.text_area("その他必要事項（服装・免許・帳票など）", "")
else:
    st.markdown("### 🌙 業務後点呼内容")
    vehicle_status = st.text_area("車両・道路・運行の状況（異常・ヒヤリ等）", "")
    route_condition = st.text_area("積載物・道路状況など特記事項", "")
    others = st.text_area("その他必要事項（報告・申し送りなど）", "")

st.markdown("---")
st.markdown("### 🖋 点呼方法・執行者")
method = st.selectbox("点呼方法", ["対面", "電話", "IT点呼"])
caller = st.text_input("点呼執行者名")
remark = st.text_area("注意・指示事項", "")

if st.button("📗 点呼を記録", type="primary", disabled=(driver_id==0)):
    if call_type == "業務前":
        exec_sql("""INSERT INTO roll_calls(call_time,driver_id,vehicle_id,call_type,alcohol_check,
                                           health_ok,fatigue_ok,sleep_ok,instruction,caller_name,remark)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                 (now_str(), driver_id, vehicle_id, call_type,
                  1 if alcohol=="無" else 0, int(health), int(fatigue), int(day_chk),
                  others, caller, remark))
    else:
        exec_sql("""INSERT INTO roll_calls(call_time,driver_id,vehicle_id,call_type,alcohol_check,
                                           vehicle_status,route_condition,instruction,caller_name,remark)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
                 (now_str(), driver_id, vehicle_id, call_type,
                  1 if alcohol=="無" else 0, vehicle_status, route_condition,
                  others, caller, remark))
    st.success("点呼記録を保存しました！")

# =========================================================
# 業種別メニュー
# =========================================================
if industry == "トラック会社":
    st.subheader("🚚 トラック会社 用メニュー")
    page = st.sidebar.radio("メニュー", [
        "（運転者）ホーム", "（運転者）点検（忘れ防止）", "（運転者）点呼（予定）",
        "（運転者）目的地（地図）",
        "（管理）車両管理", "（管理）レポート & PDF",
        "（管理）乗務/休憩（補助）", "（管理）運転者の稼働",
        "（管理）資格・講習アラーム"
    ])

    if page == "（運転者）ホーム":
        st.markdown("### 🏠 本日の予定")
        wdate = st.date_input("日付", value=date.today())
        if len(driver_map)==0 or len(vehicle_map)==0:
            st.info("先にドライバー/車両を登録してください。")
        origin = st.text_input("出発地", "")
        dest = st.text_input("目的地", "")
        cargo = st.text_input("荷物/用途", "")
        if st.button("📝 予定登録", type="primary", disabled=(driver_id==0 or vehicle_id==0)):
            exec_sql("""INSERT INTO trips(trip_date,driver_id,vehicle_id,origin,destination,cargo)
                        VALUES(?,?,?,?,?,?)""",
                     (wdate.strftime("%Y-%m-%d"), driver_id, vehicle_id, origin, dest, cargo))
            st.success("登録しました")
        df = fetch_df("""
        SELECT t.id,t.trip_date,d.name AS driver,v.plate_no AS vehicle,t.origin,t.destination,t.cargo
        FROM trips t JOIN drivers d ON d.id=t.driver_id JOIN vehicles v ON v.id=t.vehicle_id
        WHERE t.trip_date=? ORDER BY t.id DESC
        """, (today_str(),))
        show_df(df, use_container_width=True)

    elif page == "（運転者）点検（忘れ防止）":
        st.markdown("### 🔧 日常点検")
        phase = st.radio("場面", ["出発前","途中","降車後"], horizontal=True)
        lights = st.checkbox("ライトOK"); tires = st.checkbox("タイヤOK")
        brakes = st.checkbox("ブレーキOK"); mirrors = st.checkbox("ミラーOK")
        horn = st.checkbox("ホーンOK"); oil = st.checkbox("エンジンオイルOK")
        coolant = st.checkbox("冷却水OK"); leaks = st.checkbox("漏れなし")
        docs = st.checkbox("書類OK"); remark = st.text_area("備考","")
        if st.button("✅ 点検完了を登録", type="primary", disabled=(driver_id==0 or vehicle_id==0)):
            exec_sql("""INSERT INTO inspections(created_at,phase,driver_id,vehicle_id,lights_ok,tires_ok,brakes_ok,mirrors_ok,
                                                horn_ok,oil_ok,coolant_ok,leaks_ok,docs_ok,remark)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (now_str(), phase, driver_id, vehicle_id, int(lights),int(tires),int(brakes),int(mirrors),
                      int(horn),int(oil),int(coolant),int(leaks),int(docs),remark))
            st.success("点検記録しました")
        # 未実施警告（明示if/else）
        if driver_id and vehicle_id:
            missing = []
            for p in ["出発前","降車後"]:
                ck = fetch_df("""SELECT id FROM inspections
                                 WHERE date(created_at)=? AND driver_id=? AND vehicle_id=? AND phase=? LIMIT 1""",
                              (today_str(), driver_id, vehicle_id, p))
                if len(ck) == 0:
                    missing.append(p)
            if missing:
                st.warning("未実施：" + "・".join(missing))
            else:
                st.success("今日の必須点検はOK")

    elif page == "（運転者）点呼（予定）":
        st.markdown("### ⏰ 点呼の予定は『AIアシスタント』で未実施チェック可能（共通メニュー参照）")

    elif page == "（運転者）目的地（地図）":
        st.markdown("### 🗺️ 目的地（Googleマップリンク）")
        origin = st.text_input("出発地（任意）"); dest = st.text_input("目的地（住所/施設名）")
        if dest.strip() and st.button("📍 マップで開く", type="primary"):
            base="https://www.google.com/maps/dir/?api=1"; q=lambda s:s.replace(" ","+")
            url = f"{base}&destination={q(dest)}" if not origin.strip() else f"{base}&origin={q(origin)}&destination={q(dest)}"
            st.markdown(f"[Googleマップを開く]({url})")

    elif page == "（管理）車両管理":
        st.markdown("### 🧰 車両ビュー")
        show_df(fetch_df("SELECT * FROM vehicles ORDER BY id DESC"), use_container_width=True)

    elif page == "（管理）レポート & PDF":
        st.markdown("### 📊 トラック レポート")
        d1 = st.date_input("開始日", value=date.today().replace(day=1)); d2 = st.date_input("終了日", value=date.today())
        df = fetch_df("""
        SELECT t.trip_date, d.name AS driver, v.plate_no AS vehicle, t.origin, t.destination,
               COALESCE(t.distance_km,0) AS distance_km, COALESCE(t.fuel_l,0) AS fuel_l,
               COALESCE(t.expenses_yen,0) AS expenses_yen, t.cargo, t.notes
        FROM trips t JOIN drivers d ON d.id=t.driver_id JOIN vehicles v ON v.id=t.vehicle_id
        WHERE t.trip_date BETWEEN ? AND ? ORDER BY t.trip_date ASC, t.id ASC
        """, (d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")))
        show_df(df, use_container_width=True)
        if len(df)>0 and PDF_AVAILABLE:
            pdf = build_pdf(f"トラック運行レポート {d1}〜{d2}", list(df.columns), df.values.tolist())
            st.download_button("🧾 PDFダウンロード", pdf, "truck_report.pdf", "application/pdf")
        elif len(df)>0 and not PDF_AVAILABLE:
            st.warning("PDF出力は `pip install fpdf` で利用できます。")

    elif page == "（管理）乗務/休憩（補助）":
        st.markdown("### ⏱️ 補助トラッカー（シンプル）")
        st.info("開始/終了トグルなどの詳細追跡は後日追加予定。")

    elif page == "（管理）運転者の稼働":
        st.markdown("### 👥（開発中）")

    elif page == "（管理）資格・講習アラーム":
        st.markdown("### 🎓 管理者の講習アラーム")
        with st.expander("＋ 登録", expanded=True):
            n = st.text_input("氏名"); role=st.selectbox("役割",["運行","整備"])
            last = st.date_input("直近受講日", value=date.today())
            yrs = st.number_input("有効年数",1,5,2); remind = st.number_input("リマインド（日前）",1,120,30)
            if st.button("登録/更新", type="primary"):
                exec_sql("""INSERT INTO managers(name,role,last_training_date,validity_years,remind_days_before) VALUES(?,?,?,?,?)""",
                         (n.strip(), role, last.strftime("%Y-%m-%d"), int(yrs), int(remind)))
                st.success("登録しました")
        show_df(fetch_df("SELECT * FROM managers ORDER BY role,name;"), use_container_width=True)

elif industry == "バス会社":
    st.subheader("🚌 バス会社 用メニュー")
    page = st.sidebar.radio("メニュー", [
        "（運転者）ホーム/便登録", "（運転者）点検", "（運転者）点呼",
        "（運転者）ルート（停留所リンク）", "（管理）乗車記録・売上", "（管理）レポート & PDF"
    ])

    if page == "（運転者）ホーム/便登録":
        st.markdown("### 🏠 便登録")
        wdate = st.date_input("運行日", value=date.today())
        route = st.text_input("便名/路線名（必須）","")
        origin = st.text_input("出発停留所",""); dest = st.text_input("到着停留所","")
        stops = st.text_area("途中停留所（カンマ区切り）", "")
        passengers = st.number_input("想定 乗車人数", min_value=0, step=1, value=0)
        if st.button("📝 便を登録", type="primary", disabled=(route.strip()=="")):
            driver_id = driver_map.get(d_sel,0); vehicle_id = vehicle_map.get(v_sel,0)
            exec_sql("""INSERT INTO bus_trips(trip_date,route_name,driver_id,vehicle_id,origin,destination,stops,
                        passengers,revenue_yen) VALUES(?,?,?,?,?,?,?,?,?)""",
                     (wdate.strftime("%Y-%m-%d"), route.strip(), driver_id, vehicle_id, origin, dest, stops, int(passengers), 0))
            st.success("登録しました")
        df = fetch_df("""
        SELECT trip_date, route_name, (SELECT name FROM drivers WHERE id=driver_id) AS driver,
               (SELECT plate_no FROM vehicles WHERE id=vehicle_id) AS vehicle,
               origin, destination, passengers, revenue_yen
        FROM bus_trips WHERE trip_date=? ORDER BY id DESC
        """, (today_str(),))
        show_df(df, use_container_width=True)

    elif page == "（運転者）点検":
        st.markdown("### 🔧 日常点検（バス）")
        phase = st.radio("場面", ["出発前","途中","降車後"], horizontal=True)
        lights=st.checkbox("ライトOK"); tires=st.checkbox("タイヤOK"); brakes=st.checkbox("ブレーキOK")
        mirrors=st.checkbox("ミラーOK"); horn=st.checkbox("ホーンOK"); docs=st.checkbox("書類OK"); remark=st.text_area("備考","")
        if st.button("✅ 点検完了を登録", type="primary", disabled=(driver_id==0 or vehicle_id==0)):
            exec_sql("""INSERT INTO inspections(created_at,phase,driver_id,vehicle_id,lights_ok,tires_ok,brakes_ok,mirrors_ok,horn_ok,docs_ok,remark)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                     (now_str(), phase, driver_id, vehicle_id, int(lights),int(tires),int(brakes),int(mirrors),int(horn),int(docs),remark))
            st.success("点検を記録しました")

    elif page == "（運転者）点呼":
        st.markdown("### 📣 点呼（バス）")
        st.info("上部『📣 点呼記録簿』で共通入力できます。")

    elif page == "（運転者）ルート（停留所リンク）":
        st.markdown("### 🗺️ ルートリンク（Googleマップ）")
        origin = st.text_input("出発停留所"); stops = st.text_input("途中停留所（カンマ区切り）")
        dest = st.text_input("到着停留所")
        if dest.strip() and origin.strip() and st.button("📍 マップで開く", type="primary"):
            base = "https://www.google.com/maps/dir/?api=1"
            def q(s): return s.strip().replace(" ","+")
            waypoints = "|".join([q(s) for s in stops.split(",") if s.strip()]) if stops.strip() else ""
            url = f"{base}&origin={q(origin)}&destination={q(dest)}" + (f"&waypoints={waypoints}" if waypoints else "")
            st.markdown(f"[Googleマップでルートを開く]({url})")

    elif page == "（管理）乗車記録・売上":
        st.markdown("### 💺 乗車記録/売上 更新")
        d1 = st.date_input("対象日", value=date.today())
        df = fetch_df("""
        SELECT id, route_name, origin, destination, passengers, revenue_yen
        FROM bus_trips WHERE trip_date=? ORDER BY id DESC
        """, (d1.strftime("%Y-%m-%d"),))
        show_df(df, use_container_width=True)
        bid = st.number_input("更新するID", min_value=0, step=1, value=0)
        new_p = st.number_input("乗車人数", min_value=0, step=1, value=0)
        new_rev = st.number_input("売上(円)", min_value=0.0, step=100.0, value=0.0)
        if st.button("💾 更新", type="primary", disabled=(bid==0)):
            exec_sql("UPDATE bus_trips SET passengers=?, revenue_yen=? WHERE id=?", (int(new_p), float(new_rev), int(bid)))
            st.success("更新しました")

    elif page == "（管理）レポート & PDF":
        st.markdown("### 📊 バス レポート")
        d1 = st.date_input("開始日", value=date.today().replace(day=1)); d2 = st.date_input("終了日", value=date.today())
        df = fetch_df("""
        SELECT trip_date, route_name, (SELECT name FROM drivers WHERE id=driver_id) AS driver,
               (SELECT plate_no FROM vehicles WHERE id=vehicle_id) AS vehicle,
               origin, destination, passengers, revenue_yen
        FROM bus_trips WHERE trip_date BETWEEN ? AND ? ORDER BY trip_date ASC, id ASC
        """, (d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")))
        show_df(df, use_container_width=True)
        if len(df)>0 and PDF_AVAILABLE:
            pdf = build_pdf(f"バス運行レポート {d1}〜{d2}", list(df.columns), df.values.tolist())
            st.download_button("🧾 PDFダウンロード", pdf, "bus_report.pdf", "application/pdf")
        elif len(df)>0 and not PDF_AVAILABLE:
            st.warning("PDF出力は `pip install fpdf` で利用できます。")

else:  # タクシー
    st.subheader("🚕 タクシー 用メニュー")
    page = st.sidebar.radio("メニュー", [
        "（運転者）ホーム", "（運転者）配車/乗車登録", "（運転者）点検", "（運転者）点呼",
        "（管理）売上レポート & PDF", "（管理）顧客集計"
    ])

    if page == "（運転者）ホーム":
        st.markdown("### 🏠 今日の乗車一覧")
        df = fetch_df("""
        SELECT substr(ride_time,1,16) AS 乗車時刻, (SELECT name FROM drivers WHERE id=driver_id) AS 乗務員,
               (SELECT plate_no FROM vehicles WHERE id=vehicle_id) AS 車両, pickup AS 迎車, dropoff AS 降車,
               distance_km AS 距離km, fare_yen AS 料金, customer_name AS 客名, payment AS 決済
        FROM taxi_trips WHERE date(ride_time)=? ORDER BY id DESC
        """, (today_str(),))
        show_df(df, use_container_width=True)

    elif page == "（運転者）配車/乗車登録":
        st.markdown("### 🚕 乗車を登録")
        pickup = st.text_input("迎車先",""); dropoff = st.text_input("降車先","")
        dist = st.number_input("距離(km)", min_value=0.0, step=0.1, value=0.0)
        fare = st.number_input("料金(円)", min_value=0.0, step=10.0, value=0.0)
        cname = st.text_input("お客様名（任意）",""); pay = st.selectbox("決済", ["現金","カード","QR","その他"])
        note = st.text_input("メモ（任意）","")
        if st.button("📝 登録", type="primary", disabled=(driver_id==0 or vehicle_id==0 or not pickup.strip() or not dropoff.strip())):
            exec_sql("""INSERT INTO taxi_trips(ride_time,driver_id,vehicle_id,pickup,dropoff,distance_km,fare_yen,customer_name,payment,notes)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",
                     (now_str(), driver_id, vehicle_id, pickup, dropoff, dist, fare, cname, pay, note))
            st.success("乗車を登録しました")

    elif page == "（運転者）点検":
        st.markdown("### 🔧 日常点検（タクシー）")
        phase = st.radio("場面", ["出発前","降車後"], horizontal=True)
        lights=st.checkbox("ライトOK"); tires=st.checkbox("タイヤOK"); brakes=st.checkbox("ブレーキOK")
        mirrors=st.checkbox("ミラーOK"); horn=st.checkbox("ホーンOK"); docs=st.checkbox("書類OK")
        if st.button("✅ 点検完了", type="primary", disabled=(driver_id==0 or vehicle_id==0)):
            exec_sql("""INSERT INTO inspections(created_at,phase,driver_id,vehicle_id,lights_ok,tires_ok,brakes_ok,mirrors_ok,horn_ok,docs_ok)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",
                     (now_str(), phase, driver_id, vehicle_id, int(lights),int(tires),int(brakes),int(mirrors),int(horn),int(docs)))
            st.success("点検を記録しました")

    elif page == "（運転者）点呼":
        st.markdown("### 📣 点呼（タクシー）")
        st.info("上部『📣 点呼記録簿』で共通入力できます。")

    elif page == "（管理）売上レポート & PDF":
        st.markdown("### 📊 タクシー 売上レポート")
        d1 = st.date_input("開始日", value=date.today().replace(day=1)); d2 = st.date_input("終了日", value=date.today())
        df = fetch_df("""
        SELECT substr(ride_time,1,16) AS 乗車時刻, (SELECT name FROM drivers WHERE id=driver_id) AS 乗務員,
               (SELECT plate_no FROM vehicles WHERE id=vehicle_id) AS 車両,
               pickup AS 迎車, dropoff AS 降車, distance_km AS 距離km, fare_yen AS 料金, payment AS 決済, customer_name AS 客名
        FROM taxi_trips WHERE date(ride_time) BETWEEN ? AND ? ORDER BY ride_time ASC
        """, (d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")))
        show_df(df, use_container_width=True)
        if len(df)>0 and PDF_AVAILABLE:
            rows = df.values.tolist(); headers = list(df.columns)
            pdf = build_pdf(f"タクシー売上レポート {d1}〜{d2}", headers, rows)
            st.download_button("🧾 PDFダウンロード", pdf, "taxi_report.pdf", "application/pdf")
        elif len(df)>0 and not PDF_AVAILABLE:
            st.warning("PDF出力は `pip install fpdf` で利用できます。")

    elif page == "（管理）顧客集計":
        st.markdown("### 👤 顧客集計（簡易）")
        df = fetch_df("""
        SELECT COALESCE(customer_name,'（不明）') AS 客名, COUNT(*) AS 回数, SUM(COALESCE(fare_yen,0)) AS 売上
        FROM taxi_trips GROUP BY COALESCE(customer_name,'（不明）') ORDER BY 売上 DESC, 回数 DESC
        """)
        show_df(df, use_container_width=True)
        if len(df)>0:
            st.download_button("📥 顧客集計CSV", df.to_csv(index=False).encode("utf-8-sig"),
                               "taxi_customers.csv", "text/csv")

# ----------------------------
# 共通メニュー（法令リンク / AI / 点検テンプレCSV）
# ----------------------------
st.divider()
st.subheader("📚 共通メニュー")
common_page = ui_choice("共通機能", ["－", "法令リンク集", "AIアシスタント", "日常点検テンプレ（CSV取込）"], default="－")

if common_page == "法令リンク集":
    st.markdown("### 📚 法令リンク集（運行管理・整備管理）")
    with st.expander("＋ 新規リンクを登録", expanded=True):
        cat = st.selectbox("カテゴリ", ["運行管理", "整備管理", "安全指導", "教育資料", "その他"])
        ttl = st.text_input("タイトル（例：運行管理者基礎講習）")
        url = st.text_input("URL（https:// から）")
        note = st.text_area("メモ（任意）")
        if st.button("💾 追加", type="primary", disabled=not(ttl.strip() and url.strip())):
            exec_sql("INSERT INTO law_links(category,title,url,note) VALUES(?,?,?,?)", (cat, ttl.strip(), url.strip(), note.strip()))
            st.success("登録しました"); st.rerun()
    q = st.text_input("🔎 絞り込み（タイトル/URL/メモ）", "")
    df = fetch_df("""SELECT id as ID, category as カテゴリ, title as タイトル, url as URL, COALESCE(note,'') as メモ
                     FROM law_links ORDER BY category, id DESC""")
    if q.strip():
        df = df[df.apply(lambda r: q in str(r.values), axis=1)]
    show_df(df, use_container_width=True)
    if len(df):
        st.download_button("📥 CSVエクスポート", df.to_csv(index=False).encode("utf-8-sig"), "law_links.csv", "text/csv")

elif common_page == "AIアシスタント":
    st.markdown("### 🤖 AIアシスタント（操作補助＆忘れ防止）")
    drv_for_ai = st.selectbox("ドライバー（確認対象）", ["（選択してください）"] + list(driver_map.keys()))
    drv_id = driver_map.get(drv_for_ai, 0)
    colA, colB = st.columns(2)
    with colA:
        st.markdown("#### ⏰ 今日の点呼チェック")
        if drv_id:
            before = fetch_df("SELECT id FROM roll_calls WHERE date(call_time)=? AND driver_id=? AND call_type='業務前' LIMIT 1", (today_str(), drv_id))
            after  = fetch_df("SELECT id FROM roll_calls WHERE date(call_time)=? AND driver_id=? AND call_type='業務後' LIMIT 1", (today_str(), drv_id))
            if len(before)==0:
                st.warning("🚨 業務前点呼が未実施です。")
            else:
                st.success("✅ 業務前点呼 実施済")
            if len(after)==0:
                st.warning("🌙 業務後点呼が未実施です。")
            else:
                st.success("✅ 業務後点呼 実施済")
        st.text_area("📋 提案メッセージ（コピー用）", key="ai_msg", height=80,
                     value="【点呼のお願い】本日の点呼が未実施です。予定時刻になりましたら点呼を行ってください。")
    with colB:
        st.markdown("#### 🔧 今日の点検チェック（出発前/降車後）")
        if drv_id:
            miss = []
            for ph in ["出発前","降車後"]:
                ck = fetch_df("SELECT id FROM inspections WHERE date(created_at)=? AND driver_id=? AND phase=? LIMIT 1",
                              (today_str(), drv_id, ph))
                if len(ck)==0:
                    miss.append(ph)
            if miss:
                st.error("未実施：" + "・".join(miss))
            else:
                st.success("今日の必須点検は実施済みです。")

elif common_page == "日常点検テンプレ（CSV取込）":
    st.markdown("### 🧾 日常点検テンプレ（CSV取込）")
    st.caption("列：industry / section / item_name / detail(任意) / importance(HIGH/MID/LOW) / freq(daily/weekly/monthly)")
    up = st.file_uploader("CSVを選択（UTF-8/SJIS対応）", type=["csv"])
    if up:
        try:
            df = pd.read_csv(up, encoding="utf-8")
        except Exception:
            up.seek(0)
            df = pd.read_csv(up, encoding="shift_jis")
        need = {"industry","section","item_name"}
        cols_lower = {c.lower(): c for c in df.columns}
        if not need.issubset(set(cols_lower.keys())):
            st.error("列名が足りません：industry, section, item_name は必須です。")
        else:
            inserted = 0
            for _, r in df.iterrows():
                industry = str(r.get(cols_lower.get("industry"))).strip().lower() if r.get(cols_lower.get("industry")) is not None else "common"
                section  = str(r.get(cols_lower.get("section")) or "").strip()
                item     = str(r.get(cols_lower.get("item_name")) or "").strip()
                detail   = str(r.get(cols_lower.get("detail")) or "")
                imp      = str(r.get(cols_lower.get("importance")) or "MID").upper()
                freq     = str(r.get(cols_lower.get("freq")) or "daily").lower()
                if section and item:
                    exec_sql("""INSERT INTO inspection_items_master(industry,section,item_name,detail,importance,freq)
                                VALUES(?,?,?,?,?,?)""", (industry, section, item, detail, imp, freq))
                    inserted += 1
            st.success(f"取り込み完了：{inserted}件")
    st.markdown("#### 現在のテンプレ一覧")
    df = fetch_df("""SELECT industry as 業種, section as セクション, item_name as 項目, importance as 重要度, freq as 頻度, COALESCE(detail,'') as 補足
                     FROM inspection_items_master ORDER BY industry, section, id""")
    show_df(df, use_container_width=True)
