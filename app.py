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


# ======================= tampilan =======================
C_BG, C_CARD, C_LINE, C_TXT, C_MUT = "#0b0f14", "#121922", "#1e2a37", "#e8edf2", "#8693a1"
C_GOLD, C_UP, C_DN, C_BLUE = "#c9a54a", "#2fb5a0", "#e2556a", "#5b8def"

st.markdown(f"""<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"], .stApp, button, input, select, textarea {{font-family:'Inter',system-ui,sans-serif!important}}
.stApp {{background:{C_BG}}}
header[data-testid="stHeader"] {{background:transparent}}
#MainMenu, footer, [data-testid="stDecoration"], [data-testid="stStatusWidget"] {{visibility:hidden;height:0}}
.block-container {{padding-top:1.1rem;padding-bottom:4rem;max-width:760px}}
h1,h2,h3 {{letter-spacing:-.01em}}
.t9-top {{display:flex;justify-content:space-between;align-items:baseline;border-bottom:1px solid {C_LINE};padding-bottom:8px;margin-bottom:12px}}
.t9-brand {{font-weight:700;font-size:1.05rem;letter-spacing:.14em;color:{C_TXT}}}
.t9-brand span {{color:{C_GOLD}}}
.t9-date {{font-size:.74rem;color:{C_MUT};text-align:right}}
.t9-kpi {{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px;background:{C_LINE};border:1px solid {C_LINE};border-radius:10px;overflow:hidden;margin-bottom:6px}}
.t9-kpi.two {{grid-template-columns:repeat(2,minmax(0,1fr))}}
.t9-kpi div {{background:{C_CARD};padding:10px 12px}}
.t9-kpi small {{display:block;font-size:.68rem;letter-spacing:.06em;text-transform:uppercase;color:{C_MUT}}}
.t9-kpi b {{display:block;font-size:1.12rem;font-weight:600;color:{C_TXT};font-variant-numeric:tabular-nums;margin-top:2px}}
.t9-kpi em {{font-style:normal;font-size:.74rem;color:{C_MUT}}}
.t9-sec {{font-size:.72rem;letter-spacing:.12em;text-transform:uppercase;color:{C_GOLD};font-weight:600;margin:18px 0 8px}}
.t9-card {{background:{C_CARD};border:1px solid {C_LINE};border-left:3px solid {C_LINE};border-radius:8px;padding:10px 12px;margin:6px 0}}
.t9-card.ok {{border-left-color:{C_UP}}} .t9-card.sell {{border-left-color:{C_DN}}} .t9-card.on {{border-left-color:{C_GOLD}}}
.t9-row {{display:flex;justify-content:space-between;align-items:baseline;gap:8px}}
.t9-code {{font-weight:700;font-size:1rem;color:{C_TXT};letter-spacing:.02em}}
.t9-px {{font-variant-numeric:tabular-nums;font-weight:600;color:{C_TXT}}}
.t9-sub {{font-size:.78rem;color:{C_MUT};margin-top:3px;font-variant-numeric:tabular-nums}}
.t9-chip {{display:inline-block;font-size:.64rem;font-weight:700;letter-spacing:.08em;border-radius:3px;padding:1px 6px;margin-left:6px;vertical-align:2px}}
.t9-chip.ok {{background:rgba(47,181,160,.16);color:{C_UP}}} .t9-chip.sell {{background:rgba(226,85,106,.16);color:{C_DN}}}
.t9-chip.on {{background:rgba(201,165,74,.16);color:{C_GOLD}}} .t9-chip.off {{background:rgba(134,147,161,.14);color:{C_MUT}}}
.t9-bar {{height:4px;background:{C_LINE};border-radius:2px;margin-top:8px;position:relative;overflow:hidden}}
.t9-bar i {{position:absolute;left:0;top:0;bottom:0;border-radius:2px}}
.pos {{color:{C_UP}}} .neg {{color:{C_DN}}} .gold {{color:{C_GOLD}}}
.t9-note {{font-size:.78rem;color:{C_MUT};line-height:1.5}}
.t9-alert {{background:rgba(226,85,106,.10);border:1px solid rgba(226,85,106,.45);border-radius:8px;padding:10px 12px;margin:6px 0;color:{C_TXT};font-size:.88rem}}
.t9-info {{background:rgba(91,141,239,.08);border:1px solid rgba(91,141,239,.35);border-radius:8px;padding:10px 12px;margin:6px 0;color:{C_TXT};font-size:.88rem}}
div[data-testid="stTabs"] button p {{font-size:.86rem;font-weight:600}}
div[data-testid="stForm"] {{border:1px solid {C_LINE};background:{C_CARD};border-radius:10px}}
.stButton button, .stFormSubmitButton button {{border-radius:6px;font-weight:600}}
button[kind="primaryFormSubmit"] p, button[kind="primary"] p {{color:#14110a!important}}
</style>""", unsafe_allow_html=True)


# ---------- kunci kode sandi ----------
def _sandi():
    try:
        return str(st.secrets.get("APP_PASSWORD", "") or "")
    except Exception:
        return ""


if not st.session_state.get("_auth"):
    st.markdown('<div class="t9-top"><div class="t9-brand">TEMA<span>9</span> · OPERASIONAL</div><div class="t9-date">Akses terbatas</div></div>', unsafe_allow_html=True)
    kunci = _sandi()
    if not kunci:
        st.markdown('<div class="t9-alert">Kode sandi belum diatur. Tambahkan baris <b>APP_PASSWORD = "..."</b> di Secrets Streamlit.</div>', unsafe_allow_html=True)
        st.stop()
    with st.form("masuk"):
        pw = st.text_input("Kode sandi", type="password")
        if st.form_submit_button("Masuk", type="primary", width="stretch"):
            import hmac
            if hmac.compare_digest(pw.strip().encode(), kunci.strip().encode()):
                st.session_state["_auth"] = True
                st.rerun()
            st.markdown('<div class="t9-alert">Kode sandi salah.</div>', unsafe_allow_html=True)
    st.stop()


def kpi(items, two=False):
    cells = "".join(f"<div><small>{a}</small><b>{b}</b>{f'<em>{c}</em>' if c else ''}</div>" for a, b, c in items)
    st.markdown(f'<div class="t9-kpi{" two" if two else ""}">{cells}</div>', unsafe_allow_html=True)


def sec(t):
    st.markdown(f'<div class="t9-sec">{t}</div>', unsafe_allow_html=True)


def card(kind, code, chip, right, sub, bar=None):
    chip_html = f'<span class="t9-chip {chip[0]}">{chip[1]}</span>' if chip else ""
    bar_html = ""
    if bar is not None:
        w, col = bar
        bar_html = f'<div class="t9-bar"><i style="width:{max(0, min(1, w)) * 100:.0f}%;background:{col}"></i></div>'
    st.markdown(f'<div class="t9-card {kind}"><div class="t9-row"><span class="t9-code">{code}{chip_html}</span>'
                f'<span class="t9-px">{right}</span></div><div class="t9-sub">{sub}</div>{bar_html}</div>', unsafe_allow_html=True)


def sg(v):
    return "pos" if v > 0 else "neg" if v < 0 else ""


# ---------- data ----------
rows, warn, err, waktu = load_prices()
D = prepare(json.dumps(rows))
T = D["T"]; t = T - 1; CLf, PK, DDv, HIST = D["CLf"], D["PK"], D["DD"], D["HIST"]
store = Store()
jurnal_err = None
try:
    J, _ = store.load()
except Exception as e:
    jurnal_err = str(e); J = {"tx": [], "ca": [], "setelan": None}
SET = {**DEF_SET, **(J.get("setelan") or {})}
R = replay(D, J.get("tx", []))
TH, CAPF, BF, SLIP, SFE, DTAX, ARMf, TRLf = (RULE[k] for k in ("TH", "CAPF", "BF", "SLIP", "SFE", "DTAX", "ARM", "TRL"))
mode = "Senin pagi" if SET["mingguan"] else "hari bursa pertama bulan depan"
lolos = [j for j in range(N) if HIST[t, j] and DDv[t, j] <= -TH]
jual = [j for j in range(N) if R["ps"][j] and R["sh"][j] > 0]


def simpan(fn, pesan, ok="Tersimpan."):
    try:
        store.mutate(fn, pesan)
        st.session_state["_flash"] = ok
    except Exception as e:
        st.session_state["_flash"] = f"❌ {e}"
    st.rerun()


# ---------- header ----------
st.markdown(f'<div class="t9-top"><div class="t9-brand">TEMA<span>9</span> · OPERASIONAL</div>'
            f'<div class="t9-date">Harga {f_tgl(D["date"][t])}<br>diambil {waktu}</div></div>', unsafe_allow_html=True)
laba = R["E"] - R["setor"]
kpi([("Nilai porto", f_jt(R["E"]), f'<span class="{sg(laba)}">{f_jt(laba)}</span>' if R["tx"] else "belum ada setoran"),
     ("Kas RDN", f_jt(R["cash"]), f_pc(R["cash"] / R["E"]) + " menganggur" if R["E"] > 0 else ""),
     ("Lolos screening", f"{len(lolos)} / {N}", ", ".join(S[j] for j in lolos) or "—")])
if err:
    st.markdown(f'<div class="t9-alert">{err}</div>', unsafe_allow_html=True)
for w in warn[:5]:
    st.markdown(f'<div class="t9-alert">⚠ {w}</div>', unsafe_allow_html=True)
if jurnal_err:
    st.markdown(f'<div class="t9-alert">Jurnal tidak bisa dibaca: {jurnal_err}</div>', unsafe_allow_html=True)
elif not store.ok:
    st.markdown('<div class="t9-info">Jurnal belum tersambung ke GitHub: isian hanya tersimpan selama halaman terbuka. Isi GITHUB_TOKEN dan GITHUB_REPO di Secrets.</div>', unsafe_allow_html=True)
for j in jual:
    st.markdown(f'<div class="t9-alert"><b>JUAL {S[j]} {f_num(R["sh"][j] / 100)} lot</b> di pembukaan hari bursa berikutnya — penutupan '
                f'{f_tgl(D["date"][R["psT"][j]])} sudah ≤ 80% dari puncak {f_num(R["tp"][j])}.</div>', unsafe_allow_html=True)
if "_flash" in st.session_state:
    m = st.session_state.pop("_flash")
    (st.error if m.startswith("❌") else st.success)(m)

tabs = st.tabs(["Minggu ini", "Porto", "Jurnal", "Nyata vs backtest", "Setelan"])

# ---------- 1. minggu ini: order + cek ----------
with tabs[0]:
    kand = [j for j in lolos if not R["ps"][j]]
    E = R["E"]
    sec(f"Order · {mode}")
    if not R["tx"]:
        st.markdown('<div class="t9-info">Belum ada setoran. Catat setoran pertama di tab <b>Jurnal</b>, lalu order dihitung dari kas.</div>', unsafe_allow_html=True)
    elif not kand:
        st.markdown('<div class="t9-info">Tidak ada saham yang lolos: kas menunggu.</div>', unsafe_allow_html=True)
    else:
        jatah = R["cash"] / len(kand); pakai = 0.0
        for j in kand:
            pos = R["nilai"][j]; ruang = max(0.0, CAPF * E - pos); alok = min(jatah, ruang)
            px = CLf[t, j] * (1 + SLIP); lot = math.floor(alok / (px * 100 * (1 + BF))) if alok > 0 else 0; v = lot * 100 * px * (1 + BF)
            pakai += v
            card("ok" if lot else "", S[j], ("ok", "BELI") if lot else ("off", "PORSI PENUH" if ruang < px * 100 * (1 + BF) else "KAS KURANG"), f"{f_num(lot)} lot",
                 f"≈ {f_jt(v)} · harga {f_num(CLf[t, j])} · jatah {f_jt(alok)} · porsi {f_pc(pos / E if E > 0 else 0)} / 33,3%",
                 (pos / (CAPF * E) if E > 0 else 0, C_GOLD))
            if lot:
                st.button(f"Isi jurnal: beli {S[j]} {f_num(lot)} lot", key=f"isi{j}", width="stretch",
                          on_click=lambda j=j, lot=lot: st.session_state.update(
                              {"f_jenis": "beli", "f_kode": S[j], "f_lot": int(lot), "f_harga": float(CLf[t, j]), "f_nilai": 0, "_hint": "isi"}))
        st.markdown(f'<div class="t9-note">Kas {f_jt(R["cash"])} · batas per saham {f_jt(CAPF * E)} · sisa setelah order ±{f_jt(R["cash"] - pakai)}. '
                    'Perkiraan: harga penutupan terakhir + selisih 0,5% + fee 0,15%. Setelah tombol "Isi jurnal", buka tab Jurnal dan ganti harga dengan harga terisi di Stockbit.</div>',
                    unsafe_allow_html=True)

    sec("Screening · jarak ke batas −40%")
    for j in sorted(range(N), key=lambda j: DDv[t, j]):
        px, pk = CLf[t, j], PK[t, j]; bt = pk * (1 - TH); ok = j in lolos
        pegang = f" · pegang {f_num(R['sh'][j] / 100)} lot" if R["sh"][j] > 0 else ""
        card("ok" if ok else "", S[j], ("ok", "LOLOS") if ok else ("off", f"KURANG {f_pc(1 - bt / px)}"), f_num(px),
             f"dari puncak <span class='{sg(DDv[t, j])}'>{f_pc(DDv[t, j])}</span> · puncak 3 th {f_num(pk)} · lolos ≤ {f_num(math.floor(bt))}{pegang}",
             (-DDv[t, j] / TH, C_UP if ok else C_MUT))

# ---------- 2. porto + trailing ----------
with tabs[1]:
    sec("Ringkasan")
    kpi([("Total setor", f_jt(R["setor"]), ""), ("Nilai porto", f_jt(R["E"]), ""),
         ("Laba", f'<span class="{sg(laba)}">{f_jt(laba)}</span>', f_pc(laba / R["setor"]) if R["setor"] else ""),
         ("XIRR / tahun", f_pc(R["xirr"]) if np.isfinite(R["xirr"]) else "belum", "mulai dihitung setelah 30 hari"),
         ("Kas RDN", f_jt(R["cash"]), ""), ("Menganggur", f_pc(R["cash"] / R["E"]) if R["E"] > 0 else "—", "")], two=True)
    sec("Posisi & trailing stop")
    pos_ = [j for j in range(N) if R["sh"][j] > 0]
    if not pos_:
        st.markdown('<div class="t9-note">Belum ada posisi.</div>', unsafe_allow_html=True)
    for j in sorted(pos_, key=lambda j: -R["nilai"][j]):
        sh = R["sh"][j]; avg = R["cost"][j] / sh; px = CLf[t, j]; un = R["nilai"][j] - R["cost"][j]; g = px / avg - 1
        if R["ps"][j]:
            kind, chip, ts = "sell", ("sell", "JUAL BESOK"), f"puncak {f_num(R['tp'][j])} · jual ≤ {f_num(R['tp'][j] * TRLf)}"
        elif R["armed"][j]:
            stp = R["tp"][j] * TRLf
            kind, chip, ts = "on", ("on", "TRAILING AKTIF"), f"puncak {f_num(R['tp'][j])} · jual ≤ {f_num(stp)} ({f_pc(stp / px - 1)})"
        else:
            kind, chip, ts = "", ("off", "BELUM AKTIF"), f"aktif di ≥ {f_num(math.ceil(avg * ARMf))} (+30%)"
        card(kind, S[j], chip, f'<span class="{sg(un)}">{f_pc(g)}</span>',
             f"{f_num(sh / 100)} lot · rata-rata {f_num(avg, 1)} · harga {f_num(px)} · nilai {f_jt(R['nilai'][j])} "
             f"(<span class='{sg(un)}'>{f_jt(un)}</span>)<br>porsi {f_pc(R['nilai'][j] / R['E'] if R['E'] > 0 else 0)} / 33,3% · {ts}",
             (R["nilai"][j] / (CAPF * R["E"]) if R["E"] > 0 else 0, C_GOLD))
    done = [j for j in range(N) if R["real"][j] or R["div"][j]]
    if done:
        sec("Laba terealisasi & dividen")
        kpi([(S[j], f'<span class="{sg(R["real"][j] + R["div"][j])}">{f_jt(R["real"][j] + R["div"][j])}</span>',
              f"jual {f_jt(R['real'][j])} · div {f_jt(R['div'][j])}") for j in done], two=True)
    st.markdown('<div class="t9-note" style="margin-top:10px">Trailing stop aktif kalau penutupan ≥ +30% dari harga rata-rata; setelah aktif, jual di pembukaan besok kalau penutupan ≤ 80% dari puncak sejak aktif. Cocokkan dengan setelan di Stockbit.</div>', unsafe_allow_html=True)

# ---------- 3. jurnal + aksi korporasi ----------
with tabs[2]:
    if st.session_state.pop("_hint", None) == "isi":
        st.markdown('<div class="t9-info">Form terisi dari order. Ganti harga dengan harga yang benar-benar terisi di Stockbit.</div>', unsafe_allow_html=True)
    sec("Catat transaksi")
    for k, v in {"f_jenis": "setor", "f_kode": S[0], "f_lot": 0, "f_harga": 0.0, "f_nilai": 0, "f_juta": 0.0, "f_cat": ""}.items():
        st.session_state.setdefault(k, v)
    jenis = st.selectbox("Jenis", list(JENIS), format_func=JENIS.get, key="f_jenis")
    saham = jenis in ("beli", "jual", "dividen")
    with st.form("txf"):
        tgl = st.date_input("Tanggal", value=datetime.now(WIB).date(), format="DD/MM/YYYY")
        if saham:
            kode = st.selectbox("Saham", S, key="f_kode")
            c = st.columns(2)
            lot = c[0].number_input("Lot", min_value=0, step=1, key="f_lot")
            harga = c[1].number_input("Dividen / saham (Rp)" if jenis == "dividen" else "Harga / saham (Rp)", min_value=0.0, step=5.0, format="%g", key="f_harga")
            nilai = st.number_input({"beli": "Total dibayar (Rp) · 0 = otomatis + fee 0,15%", "jual": "Total diterima (Rp) · 0 = otomatis − fee 0,25%",
                                     "dividen": "Dividen bersih (Rp) · 0 = otomatis − pajak 10%"}[jenis], min_value=0, step=1000, format="%d", key="f_nilai")
        else:
            kode, lot, harga = None, 0, 0.0
            nilai = st.number_input("Nilai (Rp juta) · contoh 3 = Rp3.000.000", min_value=0.0, step=0.5, format="%g", key="f_juta") * 1e6
        cat = st.text_input("Catatan (boleh kosong)", max_chars=200, key="f_cat")
        kirim = st.form_submit_button("Simpan", type="primary", width="stretch")
    if kirim:
        auto = {"beli": lot * 100 * harga * (1 + BF), "jual": lot * 100 * harga * (1 - SFE), "dividen": lot * 100 * harga * (1 - DTAX)}.get(jenis, 0)
        v = float(nilai) if nilai > 0 else round(auto)
        salah = None
        if saham and (lot < 1 or harga <= 0):
            salah = "Isi lot dan harga."
        elif jenis == "jual" and lot * 100 > R["sh"][S.index(kode)]:
            salah = f"Lot jual lebih besar dari yang dipegang ({f_num(R['sh'][S.index(kode)] / 100)} lot)."
        elif v <= 0:
            salah = "Isi nilai."
        if salah:
            st.error(salah)
        else:
            doc = {"id": uuid.uuid4().hex[:12], "tgl": tgl.isoformat(), "jenis": jenis, "nilai": float(v), "catatan": cat.strip(), "ts": time.time()}
            if saham:
                doc.update(kode=kode, lot=int(lot), harga=float(harga))
            for k in ("f_lot", "f_harga", "f_nilai", "f_juta", "f_cat"):
                st.session_state.pop(k, None)
            simpan(lambda d: d.setdefault("tx", []).append(doc), f"{JENIS[jenis]} {doc.get('kode', '')} {doc['tgl']}",
                   f"Tersimpan: {JENIS[jenis]} {doc.get('kode', '')} {f_rp(v)}.")

    tx = list(reversed(R["tx"]))
    sec(f"Riwayat · {len(tx)} catatan")
    if R["future"]:
        st.markdown(f'<div class="t9-note">{R["future"]} transaksi bertanggal setelah data harga terakhir.</div>', unsafe_allow_html=True)
    if R["bad"]:
        st.markdown(f'<div class="t9-alert">{len(R["bad"])} catatan jual/beli tidak cocok; periksa lagi.</div>', unsafe_allow_html=True)
    if tx:
        df = pd.DataFrame([{"Tanggal": x["tgl"], "Jenis": JENIS.get(x["jenis"], x["jenis"]), "Saham": x.get("kode", ""),
                            "Lot": f_num(x["lot"]) if x.get("lot") else "", "Harga": f_num(x["harga"], 2 if x["harga"] % 1 else 0) if x.get("harga") else "",
                            "Nilai": f_rp(x["nilai"]), "Catatan": x.get("catatan", "")} for x in tx])
        st.dataframe(df, hide_index=True, width="stretch", height=min(420, 38 + 35 * len(df)))
        with st.expander("Hapus catatan"):
            lab = {x["id"]: f'{x["tgl"]} · {JENIS.get(x["jenis"])} {x.get("kode", "")} {f_rp(x["nilai"])}' for x in tx if "id" in x}
            pilih = st.selectbox("Pilih catatan", list(lab), format_func=lab.get)
            yakin = st.checkbox("Ya, hapus catatan ini")
            if st.button("Hapus", disabled=not yakin):
                simpan(lambda d: d.update(tx=[x for x in d.get("tx", []) if x.get("id") != pilih]), f"hapus {lab[pilih]}", "Catatan dihapus.")

    sec("Aksi korporasi")
    with st.expander("Catat aksi korporasi baru"):
        with st.form("caf", clear_on_submit=True):
            c = st.columns(2)
            ctgl = c[0].date_input("Tanggal ex", value=datetime.now(WIB).date(), format="DD/MM/YYYY")
            ckode = c[1].selectbox("Saham", S)
            cjen = st.selectbox("Jenis", ["Stock split", "Reverse split", "Right issue", "Spin-off", "Merger", "Dividen saham", "Lainnya"])
            crs = st.text_input("Rasio / rincian", max_chars=100, placeholder="mis. 1:5 atau 10:3 @ Rp500")
            ccat = st.text_input("Catatan", max_chars=200)
            if st.form_submit_button("Simpan catatan", width="stretch"):
                doc = {"id": uuid.uuid4().hex[:12], "tgl": ctgl.isoformat(), "kode": ckode, "jenis": cjen, "rasio": crs.strip(), "catatan": ccat.strip(), "ts": time.time()}
                simpan(lambda d: d.setdefault("ca", []).append(doc), f"CA {ckode} {cjen}")
    ca = sorted(J.get("ca", []), key=lambda x: x["tgl"], reverse=True)
    if not ca:
        st.markdown('<div class="t9-note">Belum ada catatan. Setiap ada aksi korporasi di 9 saham, catat di sini lalu kabari Claude supaya puncak 3 tahun disesuaikan.</div>', unsafe_allow_html=True)
    for x in ca:
        card("on", x["kode"], ("on", x["jenis"].upper()), x["tgl"], f"{x.get('rasio') or '—'} · {x.get('catatan') or ''}")
    if ca:
        with st.expander("Hapus catatan aksi korporasi"):
            lab = {x["id"]: f'{x["tgl"]} · {x["kode"]} {x["jenis"]}' for x in ca}
            pilih = st.selectbox("Pilih", list(lab), format_func=lab.get, key="cadel")
            if st.button("Hapus catatan CA", disabled=not st.checkbox("Ya, hapus", key="cayakin")):
                simpan(lambda d: d.update(ca=[x for x in d.get("ca", []) if x.get("id") != pilih]), "hapus CA", "Catatan dihapus.")

# ---------- 4. nyata vs backtest ----------
with tabs[3]:
    sets = [(ymd(x["tgl"]), x["nilai"] if x["jenis"] == "setor" else -x["nilai"]) for x in R["tx"] if x["jenis"] in ("setor", "tarik")]
    if not sets or not R["curve"]:
        st.markdown('<div class="t9-info">Muncul setelah ada setoran dan minimal satu hari data harga sesudahnya.</div>', unsafe_allow_html=True)
    else:
        b = sim(D, sets[0][0], sets, SET["mingguan"])
        gap = R["E"] - b["E"]
        sec("Eksekusi vs aturan sempurna")
        kpi([("Nilai nyata", f_jt(R["E"]), ""), ("Backtest", f_jt(b["E"]), ""),
             ("Selisih", f'<span class="{sg(gap)}">{f_jt(gap)}</span>', f_pc(gap / b["E"]) if b["E"] else "")])
        a = pd.DataFrame(R["curve"], columns=["d", "Porto nyata", "Total setoran"])
        bb = pd.DataFrame(b["curve"], columns=["d", "Backtest", "_"])
        g = a.merge(bb[["d", "Backtest"]], on="d", how="outer").sort_values("d")
        g["Tanggal"] = pd.to_datetime(g["d"].astype(str), format="%Y%m%d")
        for k in ("Porto nyata", "Backtest", "Total setoran"):
            g[k] = g[k] / 1e6
        import altair as alt
        L = g.melt(id_vars="Tanggal", value_vars=["Total setoran", "Backtest", "Porto nyata"], var_name="Garis", value_name="Rp juta").dropna()
        dom = ["Porto nyata", "Backtest", "Total setoran"]
        ch = alt.Chart(L).mark_line(interpolate="step-after").encode(
            x=alt.X("Tanggal:T", title=None, axis=alt.Axis(format="%b %y", labelColor=C_MUT, gridColor=C_LINE, domainColor=C_LINE, tickColor=C_LINE)),
            y=alt.Y("Rp juta:Q", title="Rp juta", axis=alt.Axis(labelColor=C_MUT, titleColor=C_MUT, gridColor=C_LINE, domainColor=C_LINE)),
            color=alt.Color("Garis:N", scale=alt.Scale(domain=dom, range=[C_UP, C_GOLD, C_DN]),
                            legend=alt.Legend(orient="bottom", title=None, labelColor=C_TXT)),
            strokeDash=alt.StrokeDash("Garis:N", scale=alt.Scale(domain=dom, range=[[1, 0], [6, 4], [1, 0]]), legend=None),
            strokeWidth=alt.StrokeWidth("Garis:N", scale=alt.Scale(domain=dom, range=[2.4, 1.6, 1.4]), legend=None),
            order=alt.Order("Garis:N", sort="ascending"),
            tooltip=[alt.Tooltip("Tanggal:T", format="%d %b %Y"), "Garis:N", alt.Tooltip("Rp juta:Q", format=",.2f")],
        ).properties(height=260, background=C_CARD).configure_view(strokeWidth=0)
        st.altair_chart(ch, width="stretch")
        nb = sum(1 for x in R["tx"] if x["jenis"] == "beli"); nj = sum(1 for x in R["tx"] if x["jenis"] == "jual")
        rows_ = [["Total setor bersih", f_jt(R["setor"]), f_jt(b["tot"])], ["Nilai porto", f_jt(R["E"]), f_jt(b["E"])],
                 ["Laba", f_jt(R["E"] - R["setor"]), f_jt(b["E"] - b["tot"])],
                 ["XIRR per tahun", f_pc(R["xirr"]) if np.isfinite(R["xirr"]) else "belum", f_pc(b["xirr"]) if np.isfinite(b["xirr"]) else "belum"],
                 ["Kas RDN", f_jt(R["cash"]), f_jt(b["cash"])], ["Transaksi beli / jual", f"{nb} / {nj}", f"{b['nb']} / {b['nj']}"]]
        rows_ += [[f"{S[j]} (lot)", f_num(R["sh"][j] / 100), f_num(b["lot"][j])] for j in range(N) if R["sh"][j] > 0 or b["lot"][j] > 0]
        st.dataframe(pd.DataFrame(rows_, columns=["Ukuran", "Nyata", "Backtest"]), hide_index=True, width="stretch")
        st.markdown(f'<div class="t9-note">Backtest memakai setoran yang sama persis dengan jurnal dan aturan yang dijalankan sempurna '
                    f'({"cek tiap Senin" if SET["mingguan"] else "cek awal bulan"}, harga beli = pembukaan + 0,5%). Selisih besar artinya eksekusi menyimpang dari aturan, '
                    'atau ada aksi korporasi yang belum disesuaikan.</div>', unsafe_allow_html=True)

# ---------- 5. setelan ----------
with tabs[4]:
    sec("Rencana setoran & waktu cek")
    with st.form("setf"):
        mg = st.radio("Waktu cek beli", [True, False], index=0 if SET["mingguan"] else 1,
                      format_func=lambda v: "Tiap Senin (hari bursa pertama tiap minggu)" if v else "Hanya hari bursa pertama tiap bulan")
        bul = st.number_input("Setoran bulanan (Rp juta)", min_value=0.0, step=0.5, format="%g", value=float(SET["bulanan"]) / 1e6)
        c = st.columns(2)
        jan = c[0].number_input("Tambahan Januari (Rp juta)", min_value=0.0, step=1.0, format="%g", value=float(SET["jan"]) / 1e6)
        jul = c[1].number_input("Tambahan Juli (Rp juta)", min_value=0.0, step=1.0, format="%g", value=float(SET["juli"]) / 1e6)
        if st.form_submit_button("Simpan setelan", width="stretch"):
            simpan(lambda d: d.update(setelan={"mingguan": mg, "bulanan": bul * 1e6, "jan": jan * 1e6, "juli": jul * 1e6}), "setelan")
    s1 = next((x for x in R["tx"] if x["jenis"] == "setor"), None)
    if s1:
        d0 = ymd(s1["tgl"]); y0, m0 = d0 // 10000, d0 // 100 % 100
        n = datetime.now(WIB); y, m = n.year, n.month + 1
        if m > 12:
            y, m = y + 1, 1
        idx = (y * 12 + m) - (y0 * 12 + m0)
        v = SET["bulanan"] + (SET["jan"] if idx >= 12 and m == 1 else 0) + (SET["juli"] if idx >= 12 and m == 7 else 0)
        kpi([("Mulai", f_tgl(d0), ""), (f"Setoran awal {BULAN[m - 1]} {y}", f_rp(v), "")], two=True)
    elif not J.get("setelan"):
        st.markdown('<div class="t9-note">Belum disimpan; angka di atas bawaan. Tambahan Januari dan Juli berlaku mulai tahun ke-2.</div>', unsafe_allow_html=True)
    sec("Aturan terkunci")
    st.markdown('<div class="t9-note">Beli hanya saham ≥40% di bawah puncak 3 tahun · kas dibagi rata ke saham yang lolos · maksimal 1/3 total kekayaan per saham · '
                'trailing stop aktif di +30% dari harga rata-rata, jual saat penutupan ≤ 80% dari puncak · fee beli 0,15%, jual 0,25% · '
                'puncak ADRO dihitung sejak spin-off AADI (5 Des 2024).</div>', unsafe_allow_html=True)
    if st.button("🔄 Muat ulang harga & jurnal", width="stretch"):
        load_prices.clear(); st.rerun()
    if st.button("🔒 Keluar (kunci aplikasi)", width="stretch"):
        st.session_state.pop("_auth", None); st.rerun()
