# -*- coding: utf-8 -*-
"""★宏观数据自动更新器（跑在 GitHub Actions，每天两次）
重算/追加 5 个宏观 CSV（与回测公式逐字一致），并发布 live 精简版供 EA 下载。

回测公式出处（2026-12-05/07 会话，2026-12-08 逐值验证）：
- tips10y_fred.csv : FRED DFII10 原始日值追加（缺失日写空）
- cot_gold_pct.csv : 数据源=CFTC 期货版年度压缩包 fut_disagg_txt_<年>.zip（futures-only）
                     net = M_Money_Positions_Long_All − M_Money_Positions_Short_All
                     pct = net 的 rolling(260, min 52) 分位
- gld_pct.csv      : Yahoo GLD 日成交量 rolling(60,min30) 分位（已验证=种子）
- gsr_pct.csv      : Yahoo GC=F/SI=F 收盘比值 rolling(60,min30) 分位（已验证=种子）
- spx_daily.csv    : Yahoo ^GSPC 收盘原始值追加
"""
import os, io, csv, ssl, json, zipfile, urllib.request
from datetime import datetime, timezone, date
from pathlib import Path

HERE = Path(__file__).resolve().parent
MACRO = HERE          # 平铺：CSV 直接放仓库根目录
SEEDS = HERE
LIVE = HERE / "live"
FRED_KEY = os.environ.get("FRED_API_KEY", "")

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE
UA = {"User-Agent": "Mozilla/5.0"}


def fetch(url, tries=3):
    last = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60, context=ctx) as r:
                return r.read()
        except Exception as e:  # 偶发 SSL/网络抖动 → 重试
            last = e
    raise last


def read_lines(p):
    return p.read_text(encoding="utf-8").splitlines()


def append_csv(p, header, rows):
    """按首列日期去重追加；文件不存在则用 header 新建"""
    MACRO.mkdir(exist_ok=True)
    have = set()
    need_nl = False
    if p.exists() and p.stat().st_size > 0:
        raw = p.read_text(encoding="utf-8")
        have = {ln.split(",")[0] for ln in raw.splitlines()[1:] if ln.strip()}
        need_nl = not raw.endswith("\n")
    new = [ln for ln in rows if ln.split(",")[0] not in have]
    if not new:
        print(f"  {p.name}: 无新行")
        return 0
    with p.open("a", encoding="utf-8", newline="\n") as f:
        if not have:  # 新文件
            f.write(header + "\n")
        if need_nl:
            f.write("\n")
        f.write("\n".join(new) + "\n")
    print(f"  {p.name}: +{len(new)} 行")
    return len(new)


# ---------- 1. TIPS10Y (FRED) ----------
def update_tips():
    if not FRED_KEY:
        print("  tips: 无 FRED_API_KEY，跳过")
        return 0
    # 起始日期动态取：文件尾日 − 7 天（CI 断档可自愈回补）
    start = "2026-11-20"
    p = MACRO / "tips10y_fred.csv"
    if p.exists() and p.stat().st_size > 0:
        for ln in reversed(read_lines(p)):
            if ln.strip() and "," in ln:
                last = ln.split(",")[0].strip()
                if len(last) == 10:
                    from datetime import timedelta
                    start = (datetime.strptime(last, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")
                break
    url = ("https://api.stlouisfed.org/fred/series/observations"
           f"?series_id=DFII10&api_key={FRED_KEY}&file_type=json"
           f"&observation_start={start}")
    j = json.loads(fetch(url).decode())
    rows = [f"{o['date']},{'' if o.get('value', '.') == '.' else o['value']}"
            for o in j.get("observations", [])]
    return append_csv(MACRO / "tips10y_fred.csv", "observation_date,DFII10", rows)


# ---------- 2. COT (CFTC 期货版年度压缩包) ----------
def cftc_zip_rows(year):
    url = f"https://www.cftc.gov/files/dea/history/fut_disagg_txt_{year}.zip"
    data = fetch(url)
    z = zipfile.ZipFile(io.BytesIO(data))
    return list(csv.reader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8", errors="replace"))))


def update_cot():
    net_p = MACRO / "cot_gold_net.csv"

    rows = None
    yr = date.today().year
    for y in (yr, yr - 1):          # 年初回退上年压缩包
        try:
            rows = cftc_zip_rows(y)
            if rows:
                break
        except Exception as e:
            print(f"  COT {y} 拉取失败: {str(e)[:60]}")
    if not rows:
        print("  cot: 无数据，跳过")
        return 0

    hdr = [h.strip() for h in rows[0]]
    i_date = hdr.index("Report_Date_as_YYYY-MM-DD")
    i_oi = hdr.index("Open_Interest_All")
    i_ml = hdr.index("M_Money_Positions_Long_All")
    i_ms = hdr.index("M_Money_Positions_Short_All")

    have = set()
    for ln in read_lines(net_p)[1:]:
        if ln.strip():
            have.add(ln.split(",")[0])
    new = []
    for r in rows[1:]:
        if not r or not r[0].startswith("GOLD - COMMODITY EXCHANGE INC."):
            continue
        d = r[i_date].strip()
        if d in have:
            continue
        mml, mms, oi = int(r[i_ml]), int(r[i_ms]), int(r[i_oi])
        new.append(f"{d},{mml},{mms},{oi},{mml - mms}")
    new.sort()
    if new:
        fresh = not net_p.exists()
        with net_p.open("a", encoding="utf-8", newline="\n") as f:
            if fresh:
                f.write("date,mml,mms,oi,net\n")
            f.write("\n".join(new) + "\n")
        print(f"  cot_gold_net: +{len(new)} 周")

    # 全量重算分位（260 周窗口，min 52）
    nets, out = [], []
    for ln in read_lines(net_p)[1:]:
        if not ln.strip():
            continue
        d, _mml, _mms, _oi, net = ln.split(",")
        nets.append(float(net))
        if len(nets) >= 52:
            win = nets[-260:]
            out.append(f"{d},{net},{sum(1 for x in win if x <= nets[-1]) / len(win)}")
    (MACRO / "cot_gold_pct.csv").write_text(
        "date,net,pct\n" + "\n".join(out) + "\n", encoding="utf-8")
    print(f"  cot_gold_pct: {len(out)} 行")
    return len(new)


# ---------- Yahoo 日线 ----------
def yahoo_daily(sym, days=110):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
           f"?interval=1d&range={days}d")
    j = json.loads(fetch(url).decode())
    r = j["chart"]["result"][0]
    ts = r.get("timestamp", [])
    q = r["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(ts):
        d = datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")
        out.append((d, q["close"][i], q.get("volume", [None])[i]))
    return out


def pct_series(pairs):
    vals = [v for _, v in pairs]
    out = {}
    for i, (d, v) in enumerate(pairs):
        if i + 1 >= 30:
            win = vals[max(0, i - 59): i + 1]
            out[d] = sum(1 for x in win if x <= v) / len(win)
    return out


def update_gld():
    rows = [(d, float(v)) for d, c, v in yahoo_daily("GLD") if v is not None]
    ps = pct_series(rows)
    return append_csv(MACRO / "gld_pct.csv", "date,pct",
                      [f"{d},{p}" for d, p in sorted(ps.items())])


def update_gsr():
    gc = {d: c for d, c, _ in yahoo_daily("GC=F") if c is not None}
    si = {d: c for d, c, _ in yahoo_daily("SI=F") if c is not None}
    ratio = [(d, gc[d] / si[d]) for d in sorted(set(gc) & set(si)) if si[d] > 0]
    ps = pct_series(ratio)
    return append_csv(MACRO / "gsr_pct.csv", "date,pct",
                      [f"{d},{p}" for d, p in sorted(ps.items())])


def update_spx():
    rows = [f"{d},{c}" for d, c, _ in yahoo_daily("%5EGSPC") if c is not None]
    return append_csv(MACRO / "spx_daily.csv", "date,close", rows)


# ---------- live 精简版（供 EA 下载） ----------
def publish_live():
    LIVE.mkdir(exist_ok=True)
    spec = [("tips10y_fred.csv", 400, "live_tips.csv"),
            ("cot_gold_pct.csv", 130, "live_cot.csv"),
            ("gld_pct.csv", 400, "live_gld.csv"),
            ("gsr_pct.csv", 400, "live_gsr.csv"),
            ("spx_daily.csv", 400, "live_spx.csv")]
    for src, n, dst in spec:
        p = MACRO / src
        if p.exists():
            lines = read_lines(p)
            (LIVE / dst).write_text("\n".join([lines[0]] + lines[-n:]) + "\n", encoding="utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    (LIVE / "stamp.txt").write_text(stamp + "\n", encoding="utf-8")
    print(f"  live 已发布（{stamp}）")



# ---------- 时代闸：TIPS 近60日斜率 → BEAR/NORMAL（写入 live/era.txt）----------
def publish_era():
    p = MACRO / "tips10y_fred.csv"
    if not p.exists():
        print("  era: 无 tips 数据，跳过")
        return
    vals = []
    for ln in read_lines(p)[1:]:
        if not ln.strip() or "," not in ln:
            continue
        v = ln.split(",", 1)[1].strip()
        if v:
            try:
                vals.append(float(v))
            except ValueError:
                pass
    if len(vals) < 30:
        print("  era: tips 数据不足 30，跳过")
        return
    recent = vals[-60:]
    n = len(recent)
    xm = (n - 1) / 2.0
    ym = sum(recent) / n
    den = sum((i - xm) ** 2 for i in range(n))
    slope = sum((i - xm) * (recent[i] - ym) for i in range(n)) / den if den > 0 else 0.0
    bear = slope > 0.010
    LIVE.mkdir(exist_ok=True)
    (LIVE / "era.txt").write_text(f"{'BEAR' if bear else 'NORMAL'}|{slope:.6f}", encoding="ascii")
    print(f"  era.txt: {'BEAR' if bear else 'NORMAL'} | 近60日斜率 {slope:+.6f}（阈值 +0.010）")


JOBS = [
    ("TIPS", update_tips),
    ("COT ", update_cot),
    ("GLD ", update_gld),
    ("GSR ", update_gsr),
    ("SPX ", update_spx),
]

if __name__ == "__main__":
    total = 0
    for name, fn in JOBS:
        print(f"[{name}]")
        try:
            total += fn() or 0
        except Exception as e:          # 单源失败不拖垮整次（workflow 保持绿）
            print(f"  ✗ 失败: {type(e).__name__}: {str(e)[:120]}")
    print(f"合计新增 {total} 行")
    publish_era()
    publish_live()
    print("DONE")
