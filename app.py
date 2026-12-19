"""TEMA9 Operasional — versi Streamlit.

File yang dibutuhkan di repo (satu folder):
  app.py              aplikasi ini
  tema9_data.json     riwayat harga TEMA9 yang sudah dibersihkan (dasar backtest)
  requirements.txt

Jurnal disimpan sebagai tema9_jurnal.json di cabang "jurnal" pada repo yang sama
(dibuat otomatis). Isi Secrets di Streamlit Cloud:
  GITHUB_TOKEN = "github_pat_..."      # fine-grained token, akses Contents: Read and write ke repo ini
  GITHUB_REPO  = "namakamu/nama-repo"
Opsional: GITHUB_BRANCH (bawaan "jurnal"), JURNAL_PATH (bawaan "tema9_jurnal.json").
"""
import base64
import json
import math
import time
import uuid
from collections import deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import streamlit as st

# ======================= aturan terkunci =======================
S = ["PTBA", "ITMG", "ADRO", "AKRA", "PGAS", "DMAS", "ANTM", "TLKM", "JPFA"]
N = len(S)
RULE = dict(TH=0.40, CAPF=1 / 3, ARM=1.3, TRL=0.8, BF=0.0015, SFE=0.0025, SLIP=0.005, DTAX=0.10)
RESET = {"ADRO": 20241205}
LOMPAT = 0.35
WIB = timezone(timedelta(hours=7))
DEF_SET = {"mingguan": True, "bulanan": 3_000_000, "jan": 30_000_000, "juli": 20_000_000}
JENIS = {"setor": "Setor ke RDN", "beli": "Beli", "jual": "Jual", "dividen": "Dividen diterima", "tarik": "Tarik dari RDN"}
BULAN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
BASE = Path(__file__).parent
EPOCH = date(1970, 1, 1).toordinal()

st.set_page_config(page_title="TEMA9 Operasional", page_icon="📈", layout="centered")


# ======================= format angka =======================
def f_num(v, d=0):
    if v is None or not np.isfinite(v):
        return "–"
    s = f"{abs(v):,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("−" if v < 0 else "") + s


def f_rp(v):
    return "–" if v is None or not np.isfinite(v) else ("−Rp" if v < 0 else "Rp") + f_num(abs(v))


def f_jt(v):
    return "–" if v is None or not np.isfinite(v) else ("−Rp" if v < 0 else "Rp") + f_num(abs(v) / 1e6, 2) + " jt"


def f_pc(v, d=1):
    return "–" if v is None or not np.isfinite(v) else f_num(v * 100, d) + "%"


def f_tgl(n):
    n = int(n)
    return f"{n % 100} {BULAN[n // 100 % 100 - 1]} {n // 10000}"


def ymd(s):
    return int(str(s).replace("-", ""))


def days(n):
    n = int(n)
    return date(n // 10000, n // 100 % 100, n % 100).toordinal()


# ======================= data harga =======================
def _num(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) else x


@st.cache_data(ttl=6 * 3600, show_spinner="Mengambil harga terbaru dari Yahoo Finance…")
def load_prices():
    d = json.loads((BASE / "tema9_data.json").read_text())
    rows = d["rows"] if isinstance(d, dict) else d
    warn, err = [], None
    try:
        import yfinance as yf

        last = rows[-1][0]
        start = (datetime.strptime(str(last), "%Y%m%d") - timedelta(days=10)).strftime("%Y-%m-%d")
        raw = yf.download([s + ".JK" for s in S], start=start, auto_adjust=False, actions=True,
                          progress=False, group_by="column", threads=True)
        if raw is not None and not raw.empty:
            raw.index = pd.to_datetime(raw.index).tz_localize(None)

            def col(f, s):
                try:
                    return raw[(f, s + ".JK")]
                except KeyError:
                    return pd.Series(np.nan, index=raw.index)

            old = {r[0]: r for r in rows[-8:]}
            for dt in raw.index:
                k = int(dt.strftime("%Y%m%d"))
                if k in old:
                    for j, s in enumerate(S):
                        a, b = old[k][2][j], _num(col("Close", s).get(dt))
                        if a and b and abs(b / a - 1) > 0.02:
                            warn.append(f"{s}: harga {f_tgl(k)} di Yahoo berubah {f_num(a)} → {f_num(b)}; cek aksi korporasi")
            prev = list(rows[-1][2])
            for dt in raw.index:
                k = int(dt.strftime("%Y%m%d"))
                if k <= rows[-1][0]:
                    continue
                op, cl, vf, dv = [], [], [], []
                for j, s in enumerate(S):
                    c, o = _num(col("Close", s).get(dt)), _num(col("Open", s).get(dt))
                    v, x = _num(col("Volume", s).get(dt)), _num(col("Dividends", s).get(dt)) or 0.0
                    if c is not None and c <= 0:
                        c = None
                    op.append(o if o and o > 0 else c); cl.append(c); vf.append(1 if (v or 0) > 0 and c is not None else 0); dv.append(x)
                    if c is not None and prev[j]:
                        ch = c / prev[j] - 1
                        if abs(ch) > LOMPAT:
                            warn.append(f"{s}: {'naik' if ch > 0 else 'turun'} {abs(ch) * 100:.0f}% pada {f_tgl(k)}; cek aksi korporasi atau data salah")
                    if c is not None:
                        prev[j] = c
                if all(c is None for c in cl):
                    continue
                rows.append([k, op, cl, vf] + ([dv] if any(dv) else []))
    except Exception as e:  # tetap jalan dengan data dasar
        err = f"Harga terbaru gagal diambil ({type(e).__name__}); memakai data s.d. {f_tgl(rows[-1][0])}."
    return rows, warn, err, datetime.now(WIB).strftime("%d/%m/%Y %H:%M WIB")


@st.cache_data(show_spinner=False)
def prepare(rows_json):
    rows = json.loads(rows_json)
    T = len(rows)
    date_ = np.array([r[0] for r in rows], dtype=np.int64)
    dd_ = np.array([days(x) for x in date_], dtype=np.int64)
    mon = date_ // 100
    OP = np.full((T, N), np.nan); CLr = np.full((T, N), np.nan); VO = np.zeros((T, N)); DV = np.zeros((T, N))
    for t, r in enumerate(rows):
        o, c, v = r[1], r[2], r[3]
        dvr = r[4] if len(r) > 4 else None
        for j in range(N):
            CLr[t, j] = np.nan if c[j] is None else c[j]
            OP[t, j] = o[j] if (o[j] is not None and o[j] > 0) else CLr[t, j]
            VO[t, j] = v[j] or 0
            DV[t, j] = (dvr[j] or 0) if dvr else 0
    CLf = pd.DataFrame(CLr).ffill().to_numpy()
    PK = np.full((T, N), np.nan); DD = np.full((T, N), np.nan); HIST = np.zeros((T, N), dtype=bool)
    for j in range(N):
        ok = np.where(~np.isnan(CLf[:, j]))[0]
        first = ok[0] if len(ok) else -1
        rs = days(RESET[S[j]]) if S[j] in RESET else None
        dq, done = deque(), False
        for t in range(T):
            if rs is not None and not done and dd_[t] >= rs:
                dq.clear(); done = True
            x = CLf[t, j]
            if not np.isnan(x):
                while dq and CLf[dq[-1], j] <= x:
                    dq.pop()
                dq.append(t)
            while dq and dd_[dq[0]] <= dd_[t] - 1095:
                dq.popleft()
            pk = CLf[dq[0], j] if dq else np.nan
            PK[t, j] = pk; DD[t, j] = x / pk - 1
            HIST[t, j] = first >= 0 and dd_[t] - dd_[first] >= 120
    FIRSTM = np.r_[True, mon[1:] != mon[:-1]]
    return dict(T=T, date=date_, dd=dd_, mon=mon, OP=OP, CLr=CLr, CLf=CLf, VO=VO, DV=DV, PK=PK, DD=DD, HIST=HIST, FIRSTM=FIRSTM)


# ======================= mesin =======================
def xirr(ts, cf):
    t0 = ts[0]
    yr = [(x - t0) / 365 for x in ts]
    f = lambda r: sum(c / (1 + r) ** y for c, y in zip(cf, yr))
    a, b = -0.99, 10.0
    fa, fb = f(a), f(b)
    if not fa * fb < 0:
        return float("nan")
    for _ in range(200):
        m = (a + b) / 2; fm = f(m)
        if abs(fm) < 1e-6 or (b - a) / 2 < 1e-10:
            return m
        if fa * fm < 0:
            b, fb = m, fm
        else:
            a, fa = m, fm
    return (a + b) / 2


def sim(D, mulai, setor, week):
    """Backtest kembar: aturan dijalankan sempurna dengan daftar setoran nyata [(yyyymmdd, nilai), ...]."""
    TH, CAPF, ARM, TRL, BF, SFE, SLIP, DTAX = (RULE[k] for k in ("TH", "CAPF", "ARM", "TRL", "BF", "SFE", "SLIP", "DTAX"))
    T, date_, dd_ = D["T"], D["date"], D["dd"]
    OP, CLr, CLf, VO, DV, DD, HIST, FIRSTM = (D[k] for k in ("OP", "CLr", "CLf", "VO", "DV", "DD", "HIST", "FIRSTM"))
    i0 = int(np.searchsorted(date_, mulai))
    if i0 >= T:
        return None
    cash = tot = 0.0
    cfT, cfV = [dd_[i0]], [0.0]
    sh = np.zeros(N); cost = np.zeros(N); tp = np.zeros(N); armed = np.zeros(N, bool); ps = np.zeros(N, bool)
    nb = nj = 0; si = 0; curve = []
    for t in range(i0, T):
        while si < len(setor) and setor[si][0] <= date_[t]:
            a = setor[si][1]; cash += a; tot += a; cfT.append(dd_[t]); cfV.append(-a); si += 1
        for j in range(N):
            if DV[t, j] > 0 and sh[j] > 0:
                cash += sh[j] * DV[t, j] * (1 - DTAX)
        tr = ~np.isnan(CLr[t]) & (VO[t] > 0)
        for j in range(N):
            if ps[j] and tr[j] and sh[j] > 0:
                g = sh[j] * OP[t, j]; cash += g - g * SLIP - g * (1 - SLIP) * SFE
                sh[j] = cost[j] = 0; armed[j] = ps[j] = False; nj += 1
        wk = week and t > 0 and (dd_[t] - EPOCH + 3) // 7 != (dd_[t - 1] - EPOCH + 3) // 7  # minggu ganti (Senin)
        if (FIRSTM[t] or wk) and t > 0:
            E = cash + sum(sh[j] * CLf[t, j] for j in range(N) if sh[j] > 0 and not np.isnan(CLf[t, j]))
            kand = [j for j in range(N) if tr[j] and HIST[t - 1, j] and DD[t - 1, j] <= -TH and not ps[j]]
            if kand:
                jatah = cash / len(kand)
                for j in kand:
                    pos = sh[j] * CLf[t, j] if sh[j] > 0 else 0.0
                    alok = min(jatah, max(0.0, CAPF * E - pos))
                    px = OP[t, j] * (1 + SLIP)
                    lots = math.floor(alok / (px * 100 * (1 + BF)))
                    if lots >= 1:
                        g = lots * 100 * OP[t, j]; c = g + g * SLIP + lots * 100 * px * BF
                        cash -= c; sh[j] += lots * 100; cost[j] += c; nb += 1
        for j in range(N):
            if sh[j] > 0 and not np.isnan(CLr[t, j]):
                avg = cost[j] / sh[j]
                if not armed[j] and CLr[t, j] >= avg * ARM:
                    armed[j] = True; tp[j] = CLr[t, j]
                if armed[j]:
                    tp[j] = max(tp[j], CLr[t, j])
                    if CLr[t, j] <= tp[j] * TRL:
                        ps[j] = True
        sv = sum(sh[j] * CLf[t, j] for j in range(N) if sh[j] > 0)
        curve.append((date_[t], cash + sv, tot))
    E = curve[-1][1]
    return dict(E=E, tot=tot, cash=cash, lot=sh / 100, nb=nb, nj=nj, curve=curve,
                xirr=xirr(cfT + [dd_[T - 1]], cfV + [E]) if dd_[T - 1] - dd_[i0] >= 30 else float("nan"))


def replay(D, tx):
    """Porto nyata dari jurnal, hari demi hari, dengan status trailing stop yang sama dengan aturan."""
    ARM, TRL = RULE["ARM"], RULE["TRL"]
    T, date_, dd_, CLr, CLf = D["T"], D["date"], D["dd"], D["CLr"], D["CLf"]
    tx = sorted(tx, key=lambda x: (ymd(x["tgl"]), x.get("ts", 0)))
    sh = np.zeros(N); cost = np.zeros(N); real = np.zeros(N); div = np.zeros(N)
    armed = np.zeros(N, bool); tp = np.zeros(N); ps = np.zeros(N, bool); psT = np.full(N, -1)
    st_ = dict(cash=0.0, setor=0.0); cfT, cfV, curve, bad = [], [], [], []

    def apply(x, tt):
        v = float(x.get("nilai") or 0); jn = x["jenis"]; j = S.index(x["kode"]) if x.get("kode") in S else -1
        if jn == "setor":
            st_["cash"] += v; st_["setor"] += v; cfT.append(tt); cfV.append(-v)
        elif jn == "tarik":
            st_["cash"] -= v; st_["setor"] -= v; cfT.append(tt); cfV.append(v)
        elif j < 0:
            bad.append(x)
        elif jn == "beli":
            if sh[j] == 0:
                armed[j] = ps[j] = False; tp[j] = 0
            st_["cash"] -= v; sh[j] += x["lot"] * 100; cost[j] += v
        elif jn == "jual":
            q = min(x["lot"] * 100, sh[j])
            if q <= 0:
                bad.append(x); return
            p = q / sh[j]; c = cost[j] * p
            real[j] += v - c; cost[j] -= c; sh[j] -= q; st_["cash"] += v
            if sh[j] <= 0:
                sh[j] = cost[j] = 0; armed[j] = ps[j] = False; tp[j] = 0; psT[j] = -1
        elif jn == "dividen":
            st_["cash"] += v; div[j] += v

    k = 0
    if tx:
        t0 = int(np.searchsorted(date_, ymd(tx[0]["tgl"])))
        for t in range(t0, T):
            while k < len(tx) and ymd(tx[k]["tgl"]) <= date_[t]:
                apply(tx[k], dd_[t]); k += 1
            for j in range(N):
                if sh[j] > 0 and not np.isnan(CLr[t, j]):
                    avg = cost[j] / sh[j]
                    if not armed[j] and CLr[t, j] >= avg * ARM:
                        armed[j] = True; tp[j] = CLr[t, j]
                    if armed[j]:
                        tp[j] = max(tp[j], CLr[t, j])
                        if not ps[j] and CLr[t, j] <= tp[j] * TRL:
                            ps[j] = True; psT[j] = t
            curve.append((date_[t], st_["cash"] + float(np.nansum(sh * CLf[t])), st_["setor"]))
    future = len(tx) - k
    while k < len(tx):
        apply(tx[k], dd_[T - 1] + 1); k += 1
    nilai = sh * CLf[T - 1]
    E = st_["cash"] + float(nilai.sum())
    xr = xirr(cfT + [dd_[T - 1]], cfV + [E]) if cfT and dd_[T - 1] - cfT[0] >= 30 else float("nan")
    return dict(sh=sh, cost=cost, real=real, div=div, armed=armed, tp=tp, ps=ps, psT=psT, cash=st_["cash"], setor=st_["setor"],
                E=E, nilai=nilai, curve=curve, xirr=xr, tx=tx, bad=bad, future=future)


# ======================= penyimpanan jurnal (GitHub) =======================
class Store:
    def __init__(self):
        sec = st.secrets if hasattr(st, "secrets") else {}
        try:
            self.token, self.repo = sec.get("GITHUB_TOKEN"), sec.get("GITHUB_REPO")
            self.branch, self.path = sec.get("GITHUB_BRANCH", "jurnal"), sec.get("JURNAL_PATH", "tema9_jurnal.json")
        except Exception:
            self.token = self.repo = None
            self.branch, self.path = "jurnal", "tema9_jurnal.json"
        self.ok = bool(self.token and self.repo)
        self.api = f"https://api.github.com/repos/{self.repo}"
        self.h = {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def _branch(self):
        r = requests.get(f"{self.api}/git/ref/heads/{self.branch}", headers=self.h, timeout=20)
        if r.status_code == 200:
            return
        if r.status_code != 404:
            raise RuntimeError(f"GitHub {r.status_code}: cek GITHUB_REPO dan izin token")
        repo = requests.get(self.api, headers=self.h, timeout=20); repo.raise_for_status()
        base = requests.get(f"{self.api}/git/ref/heads/{repo.json()['default_branch']}", headers=self.h, timeout=20); base.raise_for_status()
        c = requests.post(f"{self.api}/git/refs", headers=self.h, timeout=20,
                          json={"ref": f"refs/heads/{self.branch}", "sha": base.json()["object"]["sha"]})
        if c.status_code not in (201, 422):
            raise RuntimeError(f"Gagal membuat cabang {self.branch}: GitHub {c.status_code}")

    def load(self):
        if not self.ok:
            return st.session_state.setdefault("_lokal", {"tx": [], "ca": [], "setelan": None}), None
        self._branch()
        r = requests.get(f"{self.api}/contents/{self.path}", params={"ref": self.branch}, headers=self.h, timeout=20)
        if r.status_code == 404:
            return {"tx": [], "ca": [], "setelan": None}, None
        r.raise_for_status()
        j = r.json()
        return json.loads(base64.b64decode(j["content"]).decode()), j["sha"]

    def mutate(self, fn, pesan):
        """Baca versi terbaru, ubah, tulis; ulang sekali kalau bentrok dengan HP satunya."""
        for _ in range(3):
            data, sha = self.load()
            data = json.loads(json.dumps(data))
            fn(data)
            if not self.ok:
                st.session_state["_lokal"] = data
                return
            body = {"message": pesan, "branch": self.branch,
                    "content": base64.b64encode(json.dumps(data, ensure_ascii=False, indent=1).encode()).decode()}
            if sha:
                body["sha"] = sha
            r = requests.put(f"{self.api}/contents/{self.path}", headers=self.h, json=body, timeout=20)
            if r.status_code in (200, 201):
                return
            if r.status_code not in (409, 422):
                raise RuntimeError(f"Gagal menyimpan: GitHub {r.status_code}")
            time.sleep(1)
        raise RuntimeError("Gagal menyimpan karena bentrok; muat ulang lalu coba lagi")


# ======================= aplikasi =======================
st.markdown("""<style>
.block-container{padding-top:1.2rem;padding-bottom:3rem}
div[data-testid="stMetricValue"]{font-size:1.25rem}
.kartu{border:1px solid rgba(128,128,128,.35);border-radius:10px;padding:10px 12px;margin:6px 0}
.kartu b{font-size:1.05rem}.mut{opacity:.7;font-size:.85rem}
.lolos{background:#0d7680;color:#fff;border-radius:4px;padding:0 6px;font-size:.8rem;font-weight:700}
.jual{background:#990f3d;color:#fff;border-radius:4px;padding:0 6px;font-size:.8rem;font-weight:700}
</style>""", unsafe_allow_html=True)

st.title("TEMA9 Operasional")
rows, warn, err, waktu = load_prices()
D = prepare(json.dumps(rows))
T = D["T"]; t = T - 1; CLf, PK, DDv, HIST = D["CLf"], D["PK"], D["DD"], D["HIST"]
st.caption(f"Harga s.d. {f_tgl(D['date'][t])} · diambil {waktu} · sumber Yahoo Finance")
if err:
    st.warning(err)
for w in warn[:5]:
    st.warning("⚠ " + w)

store = Store()
if not store.ok:
    st.info("Jurnal belum tersambung ke GitHub: isian hanya tersimpan selama halaman terbuka. Isi GITHUB_TOKEN dan GITHUB_REPO di Secrets Streamlit.")
try:
    J, _ = store.load()
except Exception as e:
    st.error(f"Jurnal tidak bisa dibaca: {e}")
    J = {"tx": [], "ca": [], "setelan": None}
SET = {**DEF_SET, **(J.get("setelan") or {})}
R = replay(D, J.get("tx", []))
TH, CAPF, BF, SLIP, SFE, DTAX, ARMf, TRLf = (RULE[k] for k in ("TH", "CAPF", "BF", "SLIP", "SFE", "DTAX", "ARM", "TRL"))
mode = "Senin pagi" if SET["mingguan"] else "hari bursa pertama bulan depan"


def simpan(fn, pesan, ok="Tersimpan."):
    try:
        store.mutate(fn, pesan)
        st.session_state["_flash"] = ok
    except Exception as e:
        st.session_state["_flash"] = f"❌ {e}"
    st.rerun()


if "_flash" in st.session_state:
    m = st.session_state.pop("_flash")
    (st.error if m.startswith("❌") else st.success)(m)

if st.button("🔄 Muat ulang jurnal & harga"):
    load_prices.clear(); st.rerun()

tabs = st.tabs(["Cek", "Order", "Porto", "Trailing", "Jurnal", "Aksi korporasi", "Nyata vs backtest", "Setelan"])

# ---------- 1. cek ----------
lolos = [j for j in range(N) if HIST[t, j] and DDv[t, j] <= -TH]
with tabs[0]:
    st.subheader("Cek malam Minggu")
    st.write(f"Harga penutupan **{f_tgl(D['date'][t])}**. Lolos screening: **{', '.join(S[j] for j in lolos) or 'belum ada'}**.")
    for j in sorted(range(N), key=lambda j: DDv[t, j]):
        px, pk = CLf[t, j], PK[t, j]; bt = pk * (1 - TH)
        status = '<span class="lolos">LOLOS</span>' if j in lolos else f"kurang {f_pc(1 - bt / px)} lagi"
        pegang = f" · dipegang {f_num(R['sh'][j] / 100)} lot" if R["sh"][j] > 0 else ""
        st.markdown(f'<div class="kartu"><b>{S[j]}</b> {status}<br><span class="mut">Harga {f_num(px)} · puncak 3 th {f_num(pk)} '
                    f'· dari puncak {f_pc(DDv[t, j])} · lolos di ≤ {f_num(math.floor(bt))}{pegang}</span></div>', unsafe_allow_html=True)

# ---------- 2. order ----------
with tabs[1]:
    st.subheader("Order berikutnya")
    jual = [j for j in range(N) if R["ps"][j] and R["sh"][j] > 0]
    for j in jual:
        st.error(f"JUAL {S[j]} {f_num(R['sh'][j] / 100)} lot di pembukaan hari bursa berikutnya — penutupan {f_tgl(D['date'][R['psT'][j]])} "
                 f"sudah ≤ 80% dari puncak {f_num(R['tp'][j])}.")
    E = R["E"]; kand = [j for j in lolos if not R["ps"][j]]
    if not R["tx"]:
        st.info("Belum ada setoran di jurnal. Catat setoran pertama di tab Jurnal, lalu order dihitung dari kas yang ada.")
    jatah = R["cash"] / len(kand) if kand else 0.0
    pakai = 0.0
    for j in (kand if R["tx"] else []):
        pos = R["nilai"][j]; ruang = max(0.0, CAPF * E - pos); alok = min(jatah, ruang)
        px = CLf[t, j] * (1 + SLIP); lot = math.floor(alok / (px * 100 * (1 + BF))) if alok > 0 else 0; v = lot * 100 * px * (1 + BF)
        pakai += v
        c1, c2 = st.columns([3, 1])
        c1.markdown(f'<div class="kartu"><b>{S[j]}: {f_num(lot)} lot</b> ≈ {f_jt(v)}<br><span class="mut">Perkiraan harga {f_num(CLf[t, j])} · '
                    f'jatah kas {f_jt(alok)} · porsi sekarang {f_pc(pos / E if E > 0 else 0)} · ruang s.d. 1/3 {f_jt(ruang)}</span></div>', unsafe_allow_html=True)
        if lot:
            c2.button("Isi jurnal", key=f"isi{j}", on_click=lambda j=j, lot=lot: st.session_state.update(
                {"f_jenis": "beli", "f_kode": S[j], "f_lot": int(lot), "f_harga": float(CLf[t, j]), "f_nilai": 0.0, "_hint": "isi"}))
    if R["tx"]:
        st.write(f"Kas di RDN **{f_jt(R['cash'])}**, total kekayaan {f_jt(E)}, batas per saham {f_jt(CAPF * E)}. "
                 f"Eksekusi: **{mode}**, di harga pembukaan. Sisa kas setelah order ±{f_jt(R['cash'] - pakai)}.")
        if not lolos:
            st.write("Tidak ada saham yang lolos: kas menunggu.")
    st.caption("Perkiraan memakai harga penutupan terakhir + selisih 0,5% + fee 0,15%. Tombol 'Isi jurnal' mengisi form di tab Jurnal; ganti harganya dengan harga yang benar-benar terisi di Stockbit.")

# ---------- 3. porto ----------
with tabs[2]:
    st.subheader("Porto kita")
    laba = R["E"] - R["setor"]
    c = st.columns(2)
    c[0].metric("Total setor bersih", f_jt(R["setor"])); c[1].metric("Nilai porto", f_jt(R["E"]))
    c = st.columns(2)
    c[0].metric("Laba", f_jt(laba), f_pc(laba / R["setor"]) if R["setor"] else None)
    c[1].metric("XIRR per tahun", f_pc(R["xirr"]) if np.isfinite(R["xirr"]) else "belum")
    c = st.columns(2)
    c[0].metric("Kas di RDN", f_jt(R["cash"])); c[1].metric("Kas menganggur", f_pc(R["cash"] / R["E"]) if R["E"] > 0 else "–")
    held = [j for j in range(N) if R["sh"][j] > 0 or R["real"][j] or R["div"][j]]
    if not held:
        st.write("Belum ada posisi.")
    for j in held:
        sh = R["sh"][j]; avg = R["cost"][j] / sh if sh else float("nan"); un = R["nilai"][j] - R["cost"][j]
        st.markdown(f'<div class="kartu"><b>{S[j]}</b> · {f_num(sh / 100)} lot · porsi {f_pc(R["nilai"][j] / R["E"] if R["E"] > 0 else 0)} (batas 33,3%)<br>'
                    f'<span class="mut">Rata-rata {f_num(avg, 1)} · harga {f_num(CLf[t, j])} · modal {f_jt(R["cost"][j])} · nilai {f_jt(R["nilai"][j])} · '
                    f'untung/rugi {f_jt(un)} ({f_pc(un / R["cost"][j]) if R["cost"][j] else "–"}) · terealisasi {f_jt(R["real"][j])} · dividen {f_jt(R["div"][j])}</span></div>',
                    unsafe_allow_html=True)

# ---------- 4. trailing ----------
with tabs[3]:
    st.subheader("Status trailing stop")
    st.caption("Aktif kalau harga penutupan ≥ +30% dari harga rata-rata. Setelah aktif: jual di pembukaan besok kalau penutupan ≤ 80% dari puncak sejak aktif. Cocokkan dengan setelan Stockbit.")
    pos = [j for j in range(N) if R["sh"][j] > 0]
    if not pos:
        st.write("Belum ada posisi.")
    for j in pos:
        avg = R["cost"][j] / R["sh"][j]; px = CLf[t, j]; g = px / avg - 1
        if R["ps"][j]:
            s = f'<span class="jual">JUAL besok</span> · puncak {f_num(R["tp"][j])} · harga jual {f_num(R["tp"][j] * TRLf)}'
        elif R["armed"][j]:
            stp = R["tp"][j] * TRLf
            s = f'<span class="lolos">AKTIF</span> · puncak {f_num(R["tp"][j])} · harga jual {f_num(stp)} · jarak {f_pc(stp / px - 1)}'
        else:
            s = f"belum aktif · aktif di ≥ {f_num(math.ceil(avg * ARMf))}"
        st.markdown(f'<div class="kartu"><b>{S[j]}</b> {f_pc(g)} dari rata-rata {f_num(avg, 1)} (harga {f_num(px)})<br><span class="mut">{s}</span></div>', unsafe_allow_html=True)

# ---------- 5. jurnal ----------
with tabs[4]:
    st.subheader("Jurnal transaksi & setoran")
    if st.session_state.pop("_hint", None) == "isi":
        st.info("Form sudah terisi dari tab Order. Ganti harga dengan harga yang benar-benar terisi di Stockbit.")
    for k, v in {"f_jenis": "setor", "f_kode": S[0], "f_lot": 0, "f_harga": 0.0, "f_nilai": 0.0, "f_cat": ""}.items():
        st.session_state.setdefault(k, v)
    jenis = st.selectbox("Jenis", list(JENIS), format_func=JENIS.get, key="f_jenis")
    saham = jenis in ("beli", "jual", "dividen")
    with st.form("txf", clear_on_submit=False):
        tgl = st.date_input("Tanggal", value=datetime.now(WIB).date(), format="DD/MM/YYYY")
        if saham:
            kode = st.selectbox("Saham", S, key="f_kode")
            c = st.columns(2)
            lot = c[0].number_input("Lot", min_value=0, step=1, key="f_lot")
            harga = c[1].number_input("Dividen per saham (Rp)" if jenis == "dividen" else "Harga per saham (Rp)", min_value=0.0, step=5.0, key="f_harga")
        else:
            kode, lot, harga = None, 0, 0.0
        nilai_l = {"beli": "Total dibayar termasuk fee (Rp) — 0 = hitung otomatis", "jual": "Total diterima setelah fee (Rp) — 0 = hitung otomatis",
                   "dividen": "Dividen bersih diterima (Rp) — 0 = hitung otomatis"}.get(jenis, "Nilai (Rp)")
        nilai = st.number_input(nilai_l, min_value=0.0, step=100000.0, key="f_nilai")
        cat = st.text_input("Catatan (boleh kosong)", max_chars=200, key="f_cat")
        kirim = st.form_submit_button("Simpan", type="primary")
    if kirim:
        auto = {"beli": lot * 100 * harga * (1 + BF), "jual": lot * 100 * harga * (1 - SFE), "dividen": lot * 100 * harga * (1 - DTAX)}.get(jenis, 0)
        v = nilai if nilai > 0 else round(auto)
        salah = None
        if saham and (lot < 1 or harga <= 0):
            salah = "Isi lot dan harga."
        elif jenis == "jual" and lot * 100 > R["sh"][S.index(kode)]:
            salah = f"Lot jual lebih besar dari yang dipegang ({f_num(R['sh'][S.index(kode)] / 100)} lot)."
        elif v <= 0:
            salah = "Isi nilai (Rp)."
        if salah:
            st.error(salah)
        else:
            doc = {"id": uuid.uuid4().hex[:12], "tgl": tgl.isoformat(), "jenis": jenis, "nilai": float(v), "catatan": cat.strip(), "ts": time.time()}
            if saham:
                doc.update(kode=kode, lot=int(lot), harga=float(harga))
            for k in ("f_lot", "f_harga", "f_nilai", "f_cat"):
                st.session_state.pop(k, None)
            simpan(lambda d: d.setdefault("tx", []).append(doc), f"{JENIS[jenis]} {doc.get('kode', '')} {doc['tgl']}",
                   f"Tersimpan: {JENIS[jenis]} {doc.get('kode', '')} {f_rp(v)}.")
    st.caption("Nilai otomatis: beli + fee 0,15%, jual − fee 0,25%, dividen − pajak 10%. Kalau angka di Stockbit beda, isi angka dari Stockbit.")
    tx = list(reversed(R["tx"]))
    st.write(f"{len(tx)} catatan." + (f" {R['future']} transaksi bertanggal setelah data harga terakhir." if R["future"] else "")
             + (f" ⚠ {len(R['bad'])} catatan jual/beli tidak cocok; periksa lagi." if R["bad"] else ""))
    if tx:
        df = pd.DataFrame([{"Tanggal": x["tgl"], "Jenis": JENIS.get(x["jenis"], x["jenis"]), "Saham": x.get("kode", ""),
                            "Lot": f_num(x["lot"]) if x.get("lot") else "", "Harga": f_num(x["harga"], 2 if x["harga"] % 1 else 0) if x.get("harga") else "", "Nilai": f_rp(x["nilai"]), "Catatan": x.get("catatan", "")} for x in tx])
        st.dataframe(df, hide_index=True, width="stretch", height=min(420, 38 + 35 * len(df)))
        with st.expander("Hapus catatan"):
            lab = {x["id"]: f'{x["tgl"]} · {JENIS.get(x["jenis"])} {x.get("kode", "")} {f_rp(x["nilai"])}' for x in tx if "id" in x}
            pilih = st.selectbox("Pilih catatan", list(lab), format_func=lab.get)
            yakin = st.checkbox("Ya, hapus catatan ini")
            if st.button("Hapus", disabled=not yakin):
                simpan(lambda d: d.update(tx=[x for x in d.get("tx", []) if x.get("id") != pilih]), f"hapus {lab[pilih]}", "Catatan dihapus.")

# ---------- 6. aksi korporasi ----------
with tabs[5]:
    st.subheader("Catatan aksi korporasi")
    st.caption("Catat setiap aksi korporasi di 9 saham, lalu kabari Claude supaya puncak 3 tahun dan datanya disesuaikan.")
    with st.form("caf", clear_on_submit=True):
        c = st.columns(2)
        ctgl = c[0].date_input("Tanggal ex", value=datetime.now(WIB).date(), format="DD/MM/YYYY")
        ckode = c[1].selectbox("Saham", S)
        cjen = st.selectbox("Jenis", ["Stock split", "Reverse split", "Right issue", "Spin-off", "Merger", "Dividen saham", "Lainnya"])
        crs = st.text_input("Rasio / rincian", max_chars=100, placeholder="mis. 1:5 atau 10:3 @ Rp500")
        ccat = st.text_input("Catatan", max_chars=200)
        if st.form_submit_button("Simpan catatan"):
            doc = {"id": uuid.uuid4().hex[:12], "tgl": ctgl.isoformat(), "kode": ckode, "jenis": cjen, "rasio": crs.strip(), "catatan": ccat.strip(), "ts": time.time()}
            simpan(lambda d: d.setdefault("ca", []).append(doc), f"CA {ckode} {cjen}")
    ca = sorted(J.get("ca", []), key=lambda x: x["tgl"], reverse=True)
    if ca:
        st.dataframe(pd.DataFrame([{"Tanggal ex": x["tgl"], "Saham": x["kode"], "Jenis": x["jenis"], "Rasio": x["rasio"], "Catatan": x["catatan"]} for x in ca]),
                     hide_index=True, width="stretch")
        with st.expander("Hapus catatan CA"):
            lab = {x["id"]: f'{x["tgl"]} · {x["kode"]} {x["jenis"]}' for x in ca}
            pilih = st.selectbox("Pilih", list(lab), format_func=lab.get, key="cadel")
            if st.button("Hapus catatan CA", disabled=not st.checkbox("Ya, hapus", key="cayakin")):
                simpan(lambda d: d.update(ca=[x for x in d.get("ca", []) if x.get("id") != pilih]), "hapus CA", "Catatan dihapus.")

# ---------- 7. nyata vs backtest ----------
with tabs[6]:
    st.subheader("Nyata vs backtest")
    sets = [(ymd(x["tgl"]), x["nilai"] if x["jenis"] == "setor" else -x["nilai"]) for x in R["tx"] if x["jenis"] in ("setor", "tarik")]
    if not sets or not R["curve"]:
        st.write("Muncul setelah ada setoran dan minimal satu hari data harga sesudahnya.")
    else:
        b = sim(D, sets[0][0], sets, SET["mingguan"])
        st.caption(f"Backtest memakai setoran yang sama persis dengan jurnal, aturan dijalankan sempurna ({'cek tiap Senin' if SET['mingguan'] else 'cek awal bulan'}), "
                   "harga beli = pembukaan + 0,5%. Selisih besar artinya eksekusi menyimpang dari aturan, atau ada aksi korporasi yang belum disesuaikan.")
        gap = R["E"] - b["E"]
        c = st.columns(2)
        c[0].metric("Nilai nyata", f_jt(R["E"])); c[1].metric("Nilai backtest", f_jt(b["E"]))
        st.metric("Selisih", f_jt(gap), f_pc(gap / b["E"]) if b["E"] else None)
        a = pd.DataFrame(R["curve"], columns=["d", "Porto nyata", "Total setoran"])
        bb = pd.DataFrame(b["curve"], columns=["d", "Backtest", "_"])
        g = a.merge(bb[["d", "Backtest"]], on="d", how="outer").sort_values("d")
        g["Tanggal"] = pd.to_datetime(g["d"].astype(str), format="%Y%m%d")
        g = g.set_index("Tanggal")[["Porto nyata", "Backtest", "Total setoran"]] / 1e6
        st.line_chart(g, color=["#0d7680", "#a86b00", "#990f3d"], y_label="Rp juta")
        nb = sum(1 for x in R["tx"] if x["jenis"] == "beli"); nj = sum(1 for x in R["tx"] if x["jenis"] == "jual")
        rows_ = [["Total setor bersih", f_jt(R["setor"]), f_jt(b["tot"])], ["Nilai porto", f_jt(R["E"]), f_jt(b["E"])],
                 ["Laba", f_jt(R["E"] - R["setor"]), f_jt(b["E"] - b["tot"])],
                 ["XIRR per tahun", f_pc(R["xirr"]) if np.isfinite(R["xirr"]) else "belum", f_pc(b["xirr"]) if np.isfinite(b["xirr"]) else "belum"],
                 ["Kas di RDN", f_jt(R["cash"]), f_jt(b["cash"])], ["Transaksi beli / jual", f"{nb} / {nj}", f"{b['nb']} / {b['nj']}"]]
        rows_ += [[f"{S[j]} (lot)", f_num(R["sh"][j] / 100), f_num(b["lot"][j])] for j in range(N) if R["sh"][j] > 0 or b["lot"][j] > 0]
        st.dataframe(pd.DataFrame(rows_, columns=["Ukuran", "Nyata", "Backtest"]), hide_index=True, width="stretch")

# ---------- 8. setelan ----------
with tabs[7]:
    st.subheader("Setelan")
    with st.form("setf"):
        mg = st.radio("Waktu cek beli", [True, False], index=0 if SET["mingguan"] else 1,
                      format_func=lambda v: "Tiap Senin (hari bursa pertama tiap minggu)" if v else "Hanya hari bursa pertama tiap bulan")
        bul = st.number_input("Setoran bulanan (Rp)", min_value=0.0, step=500000.0, value=float(SET["bulanan"]))
        jan = st.number_input("Tambahan Januari, mulai tahun ke-2 (Rp)", min_value=0.0, step=1000000.0, value=float(SET["jan"]))
        jul = st.number_input("Tambahan Juli, mulai tahun ke-2 (Rp)", min_value=0.0, step=1000000.0, value=float(SET["juli"]))
        if st.form_submit_button("Simpan setelan"):
            simpan(lambda d: d.update(setelan={"mingguan": mg, "bulanan": bul, "jan": jan, "juli": jul}), "setelan")
    s1 = next((x for x in R["tx"] if x["jenis"] == "setor"), None)
    if s1:
        d0 = ymd(s1["tgl"]); y0, m0 = d0 // 10000, d0 // 100 % 100
        n = datetime.now(WIB); y, m = n.year, n.month + 1
        if m > 12:
            y, m = y + 1, 1
        idx = (y * 12 + m) - (y0 * 12 + m0)
        v = SET["bulanan"] + (SET["jan"] if idx >= 12 and m == 1 else 0) + (SET["juli"] if idx >= 12 and m == 7 else 0)
        st.write(f"Mulai {f_tgl(d0)}. Setoran berikutnya (awal {BULAN[m - 1]} {y}): **{f_rp(v)}**.")
    elif not J.get("setelan"):
        st.caption("Belum disimpan; angka di atas bawaan.")
    st.caption("Aturan terkunci: beli hanya saham ≥40% di bawah puncak 3 tahun, kas dibagi rata ke saham yang lolos, maksimal 1/3 total kekayaan per saham. "
               "Trailing stop aktif di +30% dari harga rata-rata, jual saat penutupan ≤ 80% dari puncak. Fee beli 0,15%, fee jual 0,25%. "
               "Puncak ADRO dihitung sejak spin-off AADI (5 Des 2024).")
