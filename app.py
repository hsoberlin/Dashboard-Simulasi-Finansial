"""Perbarui data harga TEMA9 (data.json) dari Yahoo Finance.

Pakai:  python3 tema9_update.py <data.json lama> <data.json baru>

Format data.json: {"rows": [[yyyymmdd, open[9], close[9], volflag[9], (div[9])], ...], "meta": {...}}
Urutan saham: PTBA, ITMG, ADRO, AKRA, PGAS, DMAS, ANTM, TLKM, JPFA.
Hanya menambah hari bursa baru di belakang; riwayat lama tidak diubah.
Lompatan harga > 35% sehari atau harga lama yang berubah di Yahoo dicatat sebagai peringatan
(tanda kemungkinan aksi korporasi atau data salah) supaya dicek manual.
"""
import json
import sys
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import yfinance as yf

S = ["PTBA", "ITMG", "ADRO", "AKRA", "PGAS", "DMAS", "ANTM", "TLKM", "JPFA"]
LOMPAT = 0.35


def num(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else float(x)


def main(src, dst):
    d = json.load(open(src))
    rows = d["rows"] if isinstance(d, dict) else d
    meta = d.get("meta", {}) if isinstance(d, dict) else {}
    last = rows[-1][0]
    last_dt = datetime.strptime(str(last), "%Y%m%d")
    start = (last_dt - timedelta(days=10)).strftime("%Y-%m-%d")

    tick = [s + ".JK" for s in S]
    raw = yf.download(tick, start=start, auto_adjust=False, actions=True, progress=False, group_by="column", threads=True)
    if raw is None or raw.empty:
        raise SystemExit("Yahoo tidak mengirim data")
    raw.index = pd.to_datetime(raw.index).tz_localize(None)

    def col(field, s):
        try:
            return raw[(field, s + ".JK")]
        except KeyError:
            return pd.Series(np.nan, index=raw.index)

    warn = []
    # cek harga lama yang berubah (biasanya karena penyesuaian split / aksi korporasi di Yahoo)
    old = {r[0]: r for r in rows[-8:]}
    for dt in raw.index:
        k = int(dt.strftime("%Y%m%d"))
        if k in old:
            for j, s in enumerate(S):
                a, b = old[k][2][j], num(col("Close", s).get(dt))
                if a and b and abs(b / a - 1) > 0.02:
                    warn.append(f"{s}: harga {k} di Yahoo berubah dari {a:,.0f} ke {b:,.0f}; cek aksi korporasi")

    prev = list(rows[-1][2])
    added = 0
    for dt in raw.index:
        k = int(dt.strftime("%Y%m%d"))
        if k <= last:
            continue
        op, cl, vf, dv = [], [], [], []
        for j, s in enumerate(S):
            c = num(col("Close", s).get(dt))
            o = num(col("Open", s).get(dt))
            v = num(col("Volume", s).get(dt))
            x = num(col("Dividends", s).get(dt)) or 0.0
            if c is not None and c <= 0:
                c = None
            op.append(o if o and o > 0 else c)
            cl.append(c)
            vf.append(1 if (v or 0) > 0 and c is not None else 0)
            dv.append(x)
            if c is not None and prev[j]:
                ch = c / prev[j] - 1
                if abs(ch) > LOMPAT:
                    warn.append(f"{s}: {'naik' if ch > 0 else 'turun'} {abs(ch) * 100:.0f}% pada {k} ({prev[j]:,.0f} → {c:,.0f}); cek aksi korporasi atau data salah")
            if c is not None:
                prev[j] = c
        if all(c is None for c in cl):
            continue
        row = [k, op, cl, vf]
        if any(dv):
            row.append(dv)
        rows.append(row)
        added += 1

    now = datetime.now(timezone(timedelta(hours=7)))
    hist = meta.get("peringatan", [])
    if warn:
        hist = [{"tgl": now.strftime("%Y-%m-%d"), "teks": w} for w in warn] + hist
    meta = {
        "sumber": "Yahoo Finance",
        "diperbarui": now.strftime("%Y-%m-%d %H:%M WIB"),
        "dataSampai": rows[-1][0],
        "hariBaru": added,
        "peringatan": hist[:20],
    }
    json.dump({"rows": rows, "meta": meta}, open(dst, "w"), separators=(",", ":"))
    print(json.dumps({"hariBaru": added, "dataSampai": rows[-1][0], "peringatanBaru": warn}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
