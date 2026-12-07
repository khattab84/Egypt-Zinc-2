#!/usr/bin/env python3
"""
سحب بيانات UN Comtrade الخاصة بالزنك (كل دول العالم + تفصيل مصر) وتوليد لوحة HTML ثنائية اللغة.

الإعداد (مرة واحدة):
    pip install comtradeapicall pandas
    سجّل مجاناً في https://comtradeplus.un.org/ واحصل على Subscription Key
    export COMTRADE_KEY="xxxxxxxx"        (Windows: setx COMTRADE_KEY "xxxxxxxx")

التشغيل:
    python egypt_zinc_comtrade.py                  # سنوي، آخر 7 سنوات
    python egypt_zinc_comtrade.py --freq M         # شهري
    python egypt_zinc_comtrade.py --mirror         # + بيانات المرآة (صادرات الشركاء إلى مصر)
    python egypt_zinc_comtrade.py --preview        # بدون مفتاح (حتى 500 سجل لكل طلب، للتجربة فقط)

المخرجات (في مجلد --out، الافتراضي ./output):
    egypt_zinc.csv   قاعدة بيانات تراكمية (تُدمج ولا تتكرر السجلات)
    index.html       اللوحة التفاعلية (افتحها في المتصفح)
"""
import argparse
import datetime as dt
import inspect
import json
import os
import sys
import time
from pathlib import Path

import pandas as pd

try:
    import comtradeapicall as ct
except ImportError:
    sys.exit("ثبّت المكتبات أولاً:  pip install comtradeapicall pandas")

EGYPT = "818"                                    # رمز مصر في Comtrade
# كتالوج أكواد HS (6 أرقام) - المجموعات:
#   core  = الزنك الأساسي (خام/أكسيد/معدن/خردة/مسحوق/منتجات)
#   other = منتجات غنية بالزنك لكن خارج الفصل 79 (رواسب، ليثوبون)
#   mixed = أكواد مختلطة لا تعزل الزنك وحده (لا تُجمع مع الأساسي)
CATALOG = [
    ("260800", "core", "Zinc ores & concentrates", "خامات الزنك ومركّزاته"),
    ("281700", "core", "Zinc oxide and zinc peroxide", "أكسيد الزنك وبيروكسيد الزنك"),
    ("790111", "core", "Zinc, not alloyed, >=99.99% Zn, unwrought", "زنك غير مخلوط نقاء 99.99% فأكثر (خام)"),
    ("790112", "core", "Zinc, not alloyed, <99.99% Zn, unwrought", "زنك غير مخلوط نقاء أقل من 99.99% (خام)"),
    ("790120", "core", "Zinc alloys, unwrought", "سبائك الزنك (خام)"),
    ("790200", "core", "Zinc waste & scrap", "خردة ونفايات الزنك"),
    ("790310", "core", "Zinc dust", "غبار الزنك"),
    ("790390", "core", "Zinc powders & flakes (other)", "مساحيق وقشور الزنك (أخرى)"),
    ("790400", "core", "Zinc bars, rods, profiles & wire", "قضبان وقطاعات وأسلاك الزنك"),
    ("790500", "core", "Zinc plates, sheets, strip & foil", "ألواح وشرائح ورقائق الزنك"),
    ("790700", "core", "Other articles of zinc", "مصنوعات أخرى من الزنك"),
    ("262011", "other", "Ash & residues containing mainly zinc: hard zinc spelter", "رماد ورواسب غالبها زنك: سبيلتر صلب"),
    ("262019", "other", "Other ash & residues containing mainly zinc", "رماد ورواسب أخرى غالبها زنك"),
    ("320642", "other", "Lithopone & pigments based on zinc sulphide", "ليثوبون وأصباغ أساسها كبريتيد الزنك"),
    ("283329", "mixed", "Other sulphates, other (zinc sulphate + cobalt/iron/manganese etc.)", "كبريتات أخرى (تشمل كبريتات الزنك وغيرها)"),
    ("283090", "mixed", "Other sulphides (includes zinc sulphide)", "كبريتيدات أخرى (تشمل كبريتيد الزنك)"),
]
DEFAULT_CODES = ",".join(c[0] for c in CATALOG)
KEY_COLS = ["source", "freqCode", "period", "reporterCode", "flowCode",
            "partnerCode", "cmdCode"]
NEEDED = {"refYear": 0, "period": "", "reporterCode": 0, "reporterDesc": "",
          "flowCode": "", "partnerCode": 0, "partnerDesc": "", "cmdCode": "",
          "cmdDesc": "", "netWgt": 0.0, "primaryValue": 0.0}


def periods(freq, start_year):
    today = dt.date.today()
    if freq == "A":
        return [str(y) for y in range(start_year, today.year + 1)]
    return [f"{y}{m:02d}" for y in range(start_year, today.year + 1)
            for m in range(1, 13) if (y, m) <= (today.year, today.month)]


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def pull(key, freq, per, flow, codes, reporter, partner, preview):
    """طلب واحد مع إعادة محاولة. يرجع DataFrame أو None."""
    kw = dict(typeCode="C", freqCode=freq, clCode="HS", period=",".join(per),
              reporterCode=reporter, cmdCode=codes, flowCode=flow,
              partnerCode=partner, partner2Code=None, customsCode=None,
              motCode=None, maxRecords=500 if preview else 250000,
              format_output="JSON", aggregateBy=None, breakdownMode="classic",
              countOnly=None, includeDesc=True)
    fn = ct.previewFinalData if preview else ct.getFinalData
    params = inspect.signature(fn).parameters          # يتجاوز اختلاف إصدارات المكتبة
    kw = {k: v for k, v in kw.items() if k in params}
    args = () if preview else (key,)
    for attempt in range(3):
        try:
            df = fn(*args, **kw)
            return df if df is not None and len(df) else None
        except Exception as e:                          # noqa: BLE001
            print(f"   محاولة {attempt + 1} فشلت: {e}")
            time.sleep(5 * (attempt + 1))
    return None


def fetch_all(a):
    key = os.environ.get("COMTRADE_KEY", "")
    if not a.preview and not key:
        sys.exit("لم أجد COMTRADE_KEY. اضبطه أو استخدم --preview للتجربة.")
    start = a.start or dt.date.today().year - 6
    per_all = periods(a.freq, start)
    step = 12                                           # حد الفترات في الطلب الواحد
    frames = []
    jobs = [("egypt", EGYPT, None, "M"), ("egypt", EGYPT, None, "X")]
    if not a.no_world:                                  # إجمالي كل دولة مع العالم (partner=0)
        jobs += [("world", None, "0", "M"), ("world", None, "0", "X")]
    if a.mirror:                                        # الشركاء كمُبلِّغين، مصر كشريك
        jobs.append(("mirror", None, EGYPT, "X"))
    for source, reporter, partner, flow in jobs:
        for chunk in chunks(per_all, step):
            print(f"[{source}] flow={flow} {chunk[0]}..{chunk[-1]}")
            df = pull(key, a.freq, chunk, flow, a.codes, reporter, partner, a.preview)
            if df is None and "," in a.codes:           # قد لا تقبل الواجهة خلط مستويات الأكواد: جرّب كل كود وحده
                parts = [pull(key, a.freq, chunk, flow, c, reporter, partner, a.preview)
                         for c in a.codes.split(",")]
                parts = [x for x in parts if x is not None]
                df = pd.concat(parts, ignore_index=True) if parts else None
            if df is not None:
                df["source"] = source
                frames.append(df)
            time.sleep(1.2)                             # لطف مع الخادم
    if not frames:
        print("لم تُرجع الواجهة بيانات (تحقق من المفتاح/الفترات).")
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def clean(df):
    for c, d in NEEDED.items():
        if c not in df.columns:
            df[c] = d
    if "freqCode" not in df.columns:
        df["freqCode"] = ""
    # إبقاء الصفوف المجمّعة فقط (بدون تفصيل وسيلة النقل/الجمارك/الشريك الثاني)
    if "motCode" in df.columns:
        df = df[pd.to_numeric(df["motCode"], errors="coerce").fillna(0) == 0]
    if "customsCode" in df.columns:
        df = df[df["customsCode"].astype(str).isin(["C00", "nan", "None", ""])]
    if "partner2Code" in df.columns:
        df = df[pd.to_numeric(df["partner2Code"], errors="coerce").fillna(0) == 0]
    for c in ("netWgt", "primaryValue"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
    df["cmdCode"] = df["cmdCode"].astype(str)
    return df


def merge_store(new, path):
    if path.exists():
        old = pd.read_csv(path, dtype={"cmdCode": str})
        new = pd.concat([old, new], ignore_index=True)
    keys = [k for k in KEY_COLS if k in new.columns]
    new = new.drop_duplicates(subset=keys, keep="last")   # الأحدث يحلّ محل الأقدم
    cols = list(dict.fromkeys(list(NEEDED) + ["source", "freqCode"] + list(new.columns)))
    return new[cols].sort_values(["source", "period", "flowCode", "cmdCode"])


def records(df):
    out = []
    for r in df.itertuples(index=False):
        mirror = r.source == "mirror"
        by_reporter = r.source in ("mirror", "world")   # الدولة المعروضة = المُبلِّغ
        out.append({
            "s": r.source, "p": str(r.period), "y": int(r.refYear) if r.refYear else int(str(r.period)[:4]),
            "fl": "M" if (r.flowCode == "M" or mirror) else "X",
            "c": str(r.cmdCode), "cd": str(r.cmdDesc),
            "pc": int(r.reporterCode if by_reporter else r.partnerCode),
            "pn": str(r.reporterDesc if by_reporter else r.partnerDesc),
            "v": round(float(r.primaryValue), 2), "w": round(float(r.netWgt), 2)})
    return out


def build_html(df, path):
    cat = [{"c": c, "g": g, "en": e, "ar": r} for c, g, e, r in CATALOG]
    stk = load_stocks(Path(__file__).resolve().parent)
    html = TEMPLATE.replace("__LOGO_B__", LOGO_B).replace("__LOGO_W__", LOGO_W) \
                   .replace("__STK__", json.dumps(stk, ensure_ascii=False)) \
                   .replace("__CAT__", json.dumps(cat, ensure_ascii=False)) \
                   .replace("__DATA__", json.dumps(records(df), ensure_ascii=False)) \
                   .replace("__UPDATED__", dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    path.write_text(html, encoding="utf-8")


# لقطة مخزون الزنك في مستودعات LME (آخر ما تيسّر وقت الإعداد). للتحديث ضع الملف data/lme_zinc_stocks.csv
# بجانب السكربت (الأعمدة: country,stock_t,live_t,cancelled_t,capacity_sqm,capacity_t,asof) فيحلّ محل هذه القيم.
STOCKS_DEFAULT = {
    "total": 142275, "total_asof": "2026-12-03",
    "opening": 142650, "live": 137400, "cancelled": 4875, "split_asof": "2026-12-02",
    "loc_asof": "2026-11-30",
    "locations": [
        {"c": "Singapore", "t": 77725, "cap_sqm": None, "cap_t": None},
        {"c": "Hong Kong", "t": 50650, "cap_sqm": 52000, "cap_t": None},
        {"c": "Taiwan", "t": 14050, "cap_sqm": None, "cap_t": None},
        {"c": "Malaysia", "t": 50, "cap_sqm": None, "cap_t": None},
    ],
    "sources": ["LME (opening stock, live/cancelled warrants)", "Westmetall (total, 3 Dec 2026)",
                "The Vault Report from LME daily report (by country, 30 Nov 2026)",
                "Hong Kong Government (HK warehouse area, end-Jun 2026)"],
    "notes": {
        "ar": ["مخزون الزنك في LME نحو 142.7 ألف طن في 2 ديسمبر 2026، بانخفاض 10% خلال 30 يوماً (The Vault Report عن تقرير LME اليومي).",
               "توزيع المخزون (تقرير 30 نوفمبر 2026): سنغافورة 54.6% وهونغ كونغ 35.6% وتايوان 9.9% وماليزيا شبه صفر.",
               "سعر LME النقدي للزنك ≈ 3,525.5 دولار/طن (3 ديسمبر 2026)، أي نحو 3.53 دولار/كجم، للمقارنة مع متوسط الأسعار المستنتج من بيانات التجارة.",
               "صدّرت الصين نحو 70.4 ألف طن زنك مكرر في سبتمبر 2026 ذهب 85% منها إلى هونغ كونغ وسنغافورة وتايوان (مواقع تسليم LME)، وارتفع مخزون LME 46% بين 23 سبتمبر و21 أكتوبر (SMM عبر Bloodstone Research).",
               "تقرير سعة المواقع من LME فصلي ويُقاس بالمتر المربع لكل المعادن مجتمعة، فلا يمكن اشتقاق استغلال حقيقي للزنك بالطن منه. مساحة المستودعات العاملة في هونغ كونغ تجاوزت 52 ألف م² (نهاية يونيو 2026، حكومة هونغ كونغ)."],
        "en": ["LME zinc stock was about 142.7K t on 2 Dec 2026, down 10% over 30 days (The Vault Report, from the LME daily report).",
               "Stock split (30 Nov 2026 report): Singapore 54.6%, Hong Kong 35.6%, Taiwan 9.9%, Malaysia ~0%.",
               "LME cash zinc ≈ USD 3,525.5/t (3 Dec 2026), i.e. about USD 3.53/kg, for comparison with implied prices from trade data.",
               "China exported about 70.4K t of refined zinc in Sep 2026, 85% of it to Hong Kong, Singapore and Taiwan (LME delivery locations); LME stocks rose 46% between 23 Sep and 21 Oct (SMM via Bloodstone Research).",
               "LME location capacity is published quarterly in square metres for all metals combined, so a true zinc utilisation in tonnes cannot be derived from it. Operating warehouse area in Hong Kong exceeded 52,000 m2 (end-Jun 2026, Hong Kong Government)."],
    },
}


def _nz(x):
    return None if x is None or (isinstance(x, float) and pd.isna(x)) else x


def load_stocks(base_dir):
    stk = json.loads(json.dumps(STOCKS_DEFAULT))
    f = Path(base_dir) / "data" / "lme_zinc_stocks.csv"
    if not f.exists():
        return stk
    d = pd.read_csv(f)
    locs, asof = [], []
    for r in d.to_dict("records"):
        locs.append({"c": str(r["country"]), "t": float(r["stock_t"]),
                     "cap_sqm": _nz(r.get("capacity_sqm")), "cap_t": _nz(r.get("capacity_t"))})
        if _nz(r.get("asof")):
            asof.append(str(r["asof"]))
    if locs:
        tot = sum(x["t"] for x in locs)
        stk.update(locations=locs, total=tot, opening=tot,
                   loc_asof=max(asof) if asof else "data/lme_zinc_stocks.csv",
                   total_asof=max(asof) if asof else "data/lme_zinc_stocks.csv",
                   split_asof=max(asof) if asof else "data/lme_zinc_stocks.csv",
                   sources=["data/lme_zinc_stocks.csv"])
        for key, col in (("live", "live_t"), ("cancelled", "cancelled_t")):
            has = col in d.columns and d[col].notna().any()
            stk[key] = float(d[col].fillna(0).sum()) if has else None
    return stk


# شعار Cypro Metal Industries (PNG مضغوط): B للخلفية الفاتحة، W للخلفية الداكنة
LOGO_B = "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"
LOGO_W = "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"


TEMPLATE = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Zinc Trade | تجارة الزنك - Cypro Metal Industries</title>
<link rel="preconnect" href="https://api.fontshare.com">
<link href="https://api.fontshare.com/v2/css?f[]=cabinet-grotesk@400,500,700,800&display=swap" rel="stylesheet">
<style>
/* DIN Next LT Arabic: خط تجاري. ضع ملفات الويب في المجلد fonts/ بجانب هذه الصفحة (انظر التعليمات) */
@font-face{font-family:'DIN Next LT Arabic';font-weight:400;font-display:swap;src:local('DIN Next LT Arabic'),local('DINNextLTArabic-Regular'),url('fonts/DINNextLTArabic-Regular.woff2') format('woff2'),url('fonts/DINNextLTArabic-Regular.woff') format('woff')}
@font-face{font-family:'DIN Next LT Arabic';font-weight:500;font-display:swap;src:local('DIN Next LT Arabic Medium'),local('DINNextLTArabic-Medium'),url('fonts/DINNextLTArabic-Medium.woff2') format('woff2'),url('fonts/DINNextLTArabic-Medium.woff') format('woff')}
@font-face{font-family:'DIN Next LT Arabic';font-weight:700;font-display:swap;src:local('DIN Next LT Arabic Bold'),local('DINNextLTArabic-Bold'),url('fonts/DINNextLTArabic-Bold.woff2') format('woff2'),url('fonts/DINNextLTArabic-Bold.woff') format('woff')}
:root{--bg:#0A0A0B;--hd:#0A0A0B;--cd:#141416;--c2:#1C1C1F;--tx:#F3F0EB;--mt:#9796A3;--bd:#2A2930;--ac:#C9A24B;--acx:#0A0A0B;--ln:#826837;color-scheme:dark}
html[data-theme="light"]{--bg:#F3F0EB;--hd:#FFFFFF;--cd:#FFFFFF;--c2:#EFF1EE;--tx:#0A0A0B;--mt:#525066;--bd:#E6E1D7;--ac:#826837;--acx:#FFFFFF;--ln:#C9A24B;color-scheme:light}
html[lang="ar"] body{font-family:'DIN Next LT Arabic','Cabinet Grotesk','Segoe UI',Tahoma,sans-serif}
html[lang="en"] body{font-family:'Cabinet Grotesk','DIN Next LT Arabic','Segoe UI',Tahoma,sans-serif}
body{margin:0;background:var(--bg);color:var(--tx);font-size:14px;line-height:1.55}
.hd{background:var(--hd);border-bottom:1px solid var(--bd);position:relative}
.hd:after{content:"";position:absolute;inset:auto 0 -1px 0;height:2px;background:linear-gradient(90deg,transparent,var(--ln),transparent)}
.hi{max-width:1200px;margin:auto;padding:14px 16px;display:flex;align-items:center;gap:16px;flex-wrap:wrap}
#lo{height:50px;width:auto;display:block}
.ti{flex:1;min-width:220px}h1{font-size:20px;font-weight:700;margin:0;line-height:1.3}
.s{color:var(--mt);font-size:12px;margin-top:2px}
.bt{display:flex;gap:8px}
button{font-family:inherit;background:var(--ac);color:var(--acx);border:0;border-radius:6px;padding:7px 14px;font-weight:700;font-size:13px;cursor:pointer}
button.o{background:transparent;color:var(--ac);border:1px solid var(--ac)}
button:focus-visible,select:focus-visible{outline:2px solid var(--ac);outline-offset:2px}
.w{max-width:1200px;margin:auto;padding:16px}
.b,.p{background:var(--cd);border:1px solid var(--bd);border-radius:10px;padding:14px;margin-bottom:12px}
.b{display:flex;flex-wrap:wrap;gap:12px}
label{font-size:12px;color:var(--mt);display:flex;flex-direction:column;gap:4px}
select{font-family:inherit;background:var(--c2);color:var(--tx);border:1px solid var(--bd);border-radius:6px;padding:7px 8px;font-size:13px;max-width:320px}
.kp{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:12px}
.k{background:var(--cd);border:1px solid var(--bd);border-top:3px solid var(--ac);border-radius:10px;padding:10px 12px}
.k span{font-size:12px;color:var(--mt)}.k div{font-size:22px;font-weight:700;direction:ltr;text-align:start;margin-top:2px}
.g{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:12px}
@media(max-width:480px){.g{grid-template-columns:1fr}}
.cv{height:300px;position:relative}.tb{overflow:auto;max-height:460px}
h3{font-size:14px;margin:0 0 8px;color:var(--ac)}
table{border-collapse:collapse;width:100%;font-size:12px;direction:ltr}
th,td{padding:6px 8px;border-bottom:1px solid var(--bd);text-align:right}th:first-child,td:first-child{text-align:left}
th{position:sticky;top:0;background:var(--cd);color:var(--ac);font-weight:700;border-bottom:1px solid var(--ac)}
tbody tr:hover td{background:var(--c2)}
.n{font-size:12px;color:var(--mt);margin-top:8px}
.ft{text-align:center;color:var(--mt);font-size:12px;padding:6px 0 20px}
#chips{display:flex;flex-wrap:wrap;gap:8px;margin:-4px 0 12px}
.chip{background:var(--c2);border:1px solid var(--ac);color:var(--ac);border-radius:999px;padding:3px 12px;cursor:pointer;font-size:12px}
.chip:after{content:" \2715";font-size:10px}
tr[data-c],tr[data-p]{cursor:pointer}
tr.sel td{background:var(--c2);color:var(--ac);font-weight:700}
.ins{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}
.ins h4{margin:0 0 6px;font-size:13px;color:var(--ac)}
.ins ul{margin:0;padding-inline-start:18px}.ins li{margin-bottom:6px;font-size:13px}
.sub2{font-size:12px;color:var(--mt);margin:0 0 10px}
.g2{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px;align-items:start}
.cv2{height:260px;position:relative}
</style></head><body>
<header class="hd"><div class="hi">
<img id="lo" alt="Cypro Metal Industries">
<div class="ti"><h1 data-i="ti"></h1><div class="s"><span data-i="upd"></span> __UPDATED__ &mdash; <span data-i="sub"></span></div></div>
<div class="bt"><button id="cl"></button><button id="th" class="o"></button><button id="lg" class="o"></button></div>
</div></header>
<div class="w">
<div class="b">
<label><span data-i="src"></span><select id="fs"></select></label>
<label><span data-i="flow"></span><select id="ff"></select></label>
<label><span data-i="prod"></span><select id="fc"></select></label>
<label><span data-i="yr"></span><select id="fy"></select></label></div>
<div id="chips"></div>
<div class="kp" id="kp"></div>
<div class="g"><div class="p"><div class="cv"><canvas id="c1"></canvas></div></div><div class="p"><div class="cv"><canvas id="c2"></canvas></div></div></div>
<div class="p"><h3 data-i="ctT"></h3><div class="sub2" data-i="hint"></div><div class="tb" id="tb"></div><div class="n" id="nt"></div></div>
<div class="p"><h3 data-i="ref"></h3><div class="sub2" data-i="hint"></div><div class="tb" id="rf"></div></div>
<div class="p"><h3 data-i="stkT"></h3><div class="sub2" id="stkSub"></div><div class="kp" id="stkKp"></div>
<div class="g2"><div class="cv2"><canvas id="c3"></canvas></div><div class="tb" id="stkTb"></div></div><div class="n" id="stkNt"></div></div>
<div class="p"><h3 data-i="insT"></h3><div class="sub2" data-i="insD"></div>
<div class="ins"><div><h4 data-i="fT"></h4><ul id="iF"></ul></div><div><h4 data-i="rT"></h4><ul id="iR"></ul></div><div><h4 data-i="nT"></h4><ul id="iN"></ul></div></div></div>
<div class="ft" data-i="ft"></div>
</div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<script>
const CAT=__CAT__,G={};CAT.forEach(c=>G[c.c]=c);
const STK=__STK__;
const D=__DATA__.filter(r=>G[r.c]),$=i=>document.getElementById(i),f0=n=>Math.round(n).toLocaleString('en-US'),CH={};
const esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const LG={dark:'data:image/png;base64,__LOGO_W__',light:'data:image/png;base64,__LOGO_B__'};
const PAL={dark:['#C9A24B','#7E8F79','#9796A3','#B4A487','#5E7358','#BAB9C2','#826837','#9EAB9B','#757385'],light:['#826837','#5E7358','#525066','#B4A487','#7E8F79','#9796A3','#9B865F','#9EAB9B','#757385']};
const cv=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const T={
ar:{ti:'تجارة الزنك: دراسة دولية وتفصيل مصر (UN Comtrade)',upd:'آخر تحديث للوحة:',sub:'القيم بالدولار الأمريكي، والأوزان من حقل الوزن الصافي حين يُبلَّغ.',src:'المصدر',flow:'الاتجاه',prod:'المنتج',yr:'السنة',
s_world:'عالمي: إجمالي كل دولة مع العالم',s_egypt:'مصر: حسب الدولة الشريكة',s_mirror:'مصر: بيانات المرآة (الشركاء → مصر)',imp:'واردات',exp:'صادرات',ally:'كل السنوات',
g_all:'الكل (ALL): كل الأكواد',clr:'مسح الفلاتر',hint:'اضغط على أي صف لتصفية اللوحة عليه، واضغط عليه مرة أخرى للعودة.',chp:'المنتج',chc:'الدولة',chy:'السنة',insT:'التحليل والتوصيات',insD:'مولّدة تلقائياً من البيانات المحمّلة وفق الفلاتر الحالية؛ إرشادية وليست نصيحة استثمارية.',fT:'أبرز النتائج',rT:'التوصيات',nT:'ملاحظات مهمة',c1p:'القيمة السنوية حسب المنتج (USD)',ctT:'التفصيل حسب الدولة',stkT:'مخزون الزنك في مستودعات LME عالمياً',stk_tot:'إجمالي المخزون (آخر تحديث)',stk_open:'مخزون الافتتاح',stk_live:'Warrants حية',stk_can:'Warrants ملغاة',stk_cp:'نسبة الملغاة',stk_c1:'المخزون الفعلي حسب البلد/المنطقة (طن)',stk_cap:'السعة (طن)',sth1:'البلد/المنطقة',sth2:'المخزون (طن)',sth3:'الحصة %',sth4:'السعة (م²)',sth5:'السعة (طن)',sth6:'الاستغلال',stk_nt:'تقرير سعة المواقع من LME فصلي ويُقاس بالمتر المربع لكل المعادن مجتمعة، لذا لا تُحسب نسبة استغلال للزنك إلا إذا زوّدت السعة بالطن في data/lme_zinc_stocks.csv.',g_core:'الزنك الأساسي (خام وأكسيد ومعدن وخردة ومسحوق ومنتجات)',g_79:'الفصل 79 فقط (الزنك المعدني ومصنوعاته)',g_other:'منتجات أخرى غنية بالزنك (رواسب، ليثوبون)',g_mixed:'أكواد مختلطة: لا تعزل الزنك وحده (لا تُجمع مع الأساسي)',grp:{core:'أساسي',other:'أخرى غنية بالزنك',mixed:'مختلط'},ref:'مرجع أكواد HS المستخدمة',rc:'الكود',rd:'الوصف',rg:'المجموعة',
n_prod:'ملاحظة: أوزان الأكسيد والخامات والرواسب أوزان إجمالية وليست محتوى الزنك الصافي. الأكواد المختلطة تضم معادن أخرى ولا يجوز اعتبارها زنكاً خالصاً.',
k1:'إجمالي القيمة (USD)',k2:'الوزن الصافي (طن)',k3:'متوسط السعر (USD/كجم)',k4:'عدد الدول',k5:'حصة أعلى 5 دول',
c1:'القيمة السنوية حسب الدولة (USD)',c2:'أعلى 10 دول (الفترة المختارة)',oth:'أخرى',th1:'الدولة',th2:'القيمة USD',th3:'الوزن (طن)',th4:'الحصة %',th5:'USD/كجم',
n_world:'كل دولة تُبلِّغ بتجارتها الإجمالية مع العالم، ولا تُجمع بالضرورة أرقام الواردات مع الصادرات لتتطابق (CIF/FOB وتوقيت التسجيل). الدول التي لم تُبلِّغ بعد عن سنة معينة لا تظهر فيها، فلا تقارن السنة الأخيرة بغيرها قبل اكتمال التبليغ.',
n_egypt:'أرقام مصر كما أبلغت بها الجهات المصرية، حسب الدولة الشريكة.',n_mirror:'بيانات المرآة: ما أبلغت به الدول الشريكة كصادرات إلى مصر؛ قد تختلف عن أرقام مصر (CIF/FOB وتوقيت التسجيل).',nodata:'لا توجد بيانات بعد.',lg:'English',tm_l:'الوضع الفاتح',tm_d:'الوضع الداكن',ft:'Cypro Metal Industries | المصدر: UN Comtrade'},
en:{ti:'Zinc Trade: Global Study & Egypt Detail (UN Comtrade)',upd:'Dashboard last updated:',sub:'Values in US dollars; weights from the net-weight field where reported.',src:'Source',flow:'Flow',prod:'Product',yr:'Year',
s_world:'World: each country\'s total with the world',s_egypt:'Egypt: by partner country',s_mirror:'Egypt: mirror data (partners → Egypt)',imp:'Imports',exp:'Exports',ally:'All years',
g_all:'ALL: every code',clr:'Clear filters',hint:'Click any row to filter the dashboard to it; click again to go back.',chp:'Product',chc:'Country',chy:'Year',insT:'Insights & Recommendations',insD:'Auto-generated from the loaded data under the current filters; indicative, not investment advice.',fT:'Key findings',rT:'Recommendations',nT:'Important notes',c1p:'Annual value by product (USD)',ctT:'Breakdown by country',stkT:'Global zinc stocks in LME warehouses',stk_tot:'Total stock (latest)',stk_open:'Opening stock',stk_live:'Live warrants',stk_can:'Cancelled warrants',stk_cp:'Cancelled share',stk_c1:'Actual stock by country/region (t)',stk_cap:'Capacity (t)',sth1:'Country/region',sth2:'Stock (t)',sth3:'Share %',sth4:'Capacity (m²)',sth5:'Capacity (t)',sth6:'Utilisation',stk_nt:'LME location capacity is published quarterly in square metres for all metals combined, so zinc utilisation is only computed if you supply capacity in tonnes in data/lme_zinc_stocks.csv.',g_core:'Core zinc (ores, oxide, metal, scrap, powder, articles)',g_79:'Chapter 79 only (zinc metal & articles)',g_other:'Other zinc-rich products (residues, lithopone)',g_mixed:'Mixed codes: do not isolate zinc (not added to core)',grp:{core:'Core',other:'Other zinc-rich',mixed:'Mixed'},ref:'HS codes reference',rc:'Code',rd:'Description',rg:'Group',
n_prod:'Note: weights for oxide, ores and residues are gross weights, not contained zinc. Mixed codes include other metals and must not be read as pure zinc.',
k1:'Total value (USD)',k2:'Net weight (tonnes)',k3:'Avg price (USD/kg)',k4:'Countries',k5:'Top-5 share',
c1:'Annual value by country (USD)',c2:'Top 10 countries (selected period)',oth:'Other',th1:'Country',th2:'Value USD',th3:'Weight (t)',th4:'Share %',th5:'USD/kg',
n_world:'Each country reports its own total trade with the world. Imports and exports will not necessarily reconcile (CIF/FOB, recording timing). Countries that have not yet reported for a year are missing from it, so do not compare the latest year with earlier ones until reporting is complete.',
n_egypt:'Egypt figures as reported by Egypt, by partner country.',n_mirror:'Mirror data: what partner countries reported as exports to Egypt; may differ from Egypt\'s own figures (CIF/FOB, recording timing).',nodata:'No data yet.',lg:'العربية',tm_l:'Light mode',tm_d:'Dark mode',ft:'Cypro Metal Industries | Source: UN Comtrade'}};
let FCSEL='__core',PREVP=null,CSEL='';
const isCode=c=>/^\d/.test(c);
const inSel=(r,c)=>c==='__all'?true:c.startsWith('__')?(c==='__79'?r.c.startsWith('79'):G[r.c].g===c.slice(2)):r.c===c;
let L='ar',TH='dark';try{L=localStorage.getItem('lang')||'ar';TH=localStorage.getItem('theme')||'dark'}catch(e){}
const tr=(a,e)=>L==='ar'?a:e;
const M=n=>{const a=Math.abs(n);return a>=1e9?(n/1e9).toFixed(2)+'B':a>=1e6?(n/1e6).toFixed(1)+'M':a>=1e3?(n/1e3).toFixed(1)+'K':String(Math.round(n))};
const pc=x=>(x>=0?'+':'')+x.toFixed(1)+'%';
const prodLabel=()=>isCode(FCSEL)?FCSEL+' - '+G[FCSEL][L]:T[L]['g_'+FCSEL.slice(2)];
function fill(id,pairs,val){const s=$(id);s.innerHTML='';pairs.forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;s.appendChild(o)});
s.value=pairs.some(p=>String(p[0])===String(val))?val:(pairs[0]?pairs[0][0]:'')}
function chrome(){const t=T[L];$('th').textContent=TH==='dark'?t.tm_l:t.tm_d;$('lg').textContent=t.lg;$('cl').textContent=t.clr;$('lo').src=LG[TH]}
function setTheme(x){TH=x;try{localStorage.setItem('theme',x)}catch(e){}document.documentElement.dataset.theme=x;chrome();draw()}
function setLang(l){L=l;try{localStorage.setItem('lang',l)}catch(e){}
document.documentElement.lang=l;document.documentElement.dir=l==='ar'?'rtl':'ltr';
document.querySelectorAll('[data-i]').forEach(e=>e.textContent=T[l][e.dataset.i]);chrome();
const k={fs:$('fs').value||'world',ff:$('ff').value||'M',fc:FCSEL,fy:$('fy').value||''},t=T[l];
const ys=[...new Set(D.map(r=>r.y))].sort().reverse();
fill('fs',['world','egypt','mirror'].filter(s=>D.some(r=>r.s===s)).map(s=>[s,t['s_'+s]]),k.fs);
fill('ff',[['M',t.imp],['X',t.exp]],k.ff);
fill('fc',[['__all',t.g_all],['__core',t.g_core],['__79',t.g_79],['__other',t.g_other],['__mixed',t.g_mixed]].concat(CAT.map(c=>[c.c,c.c+' - '+c[l]])),k.fc);
fill('fy',[['',t.ally]].concat(ys.map(y=>[String(y),String(y)])),k.fy);
draw()}
function mk(id,c){if(CH[id])CH[id].destroy();CH[id]=new Chart($(id),c)}
function sync(){$('fc').value=FCSEL;draw()}
function selProd(code){if(FCSEL===code){FCSEL=PREVP||'__core';PREVP=null}else{if(!isCode(FCSEL))PREVP=FCSEL;FCSEL=code}sync()}
function togC(n){CSEL=CSEL===n?'':n;draw()}
function clearAll(){FCSEL='__core';PREVP=null;CSEL='';$('fy').value='';sync()}
const sumBy=(rows,key)=>{const m=new Map();rows.forEach(r=>{const k=key(r),o=m.get(k)||{v:0,w:0,vw:0};o.v+=r.v;o.w+=r.w;if(r.w>0)o.vw+=r.v;m.set(k,o)});return m};
function insights(base,s,fl){
const F=[],R=[],N=[],fw=fl==='M'?tr('واردات','imports'):tr('صادرات','exports');
const Y={};base.forEach(r=>{const o=Y[r.y]||(Y[r.y]={v:0,w:0,vw:0,n:new Set()});o.v+=r.v;o.w+=r.w;if(r.w>0)o.vw+=r.v;o.n.add(r.pn)});
const ys=Object.keys(Y).map(Number).sort((a,b)=>a-b);
if(ys.length){
let yc=ys[ys.length-1],inc=false;
if(s==='world'&&!CSEL&&ys.length>1&&Y[yc].n.size<0.85*Y[ys[ys.length-2]].n.size){inc=true;yc=ys[ys.length-2]}
const cur=Y[yc],prv=Y[yc-1],cn=sumBy(base.filter(r=>r.y===yc),r=>r.pn),pn=prv?sumBy(base.filter(r=>r.y===yc-1),r=>r.pn):null;
const L3=[...cn.entries()].sort((a,b)=>b[1].v-a[1].v),tot=cur.v;
const who=CSEL?' ('+CSEL+')':'';
F.push(tr(`في ${yc}: بلغت ${fw} ${prodLabel()} نحو ${M(tot)} دولار عبر ${cur.n.size} دولة${who}.`,`In ${yc}: ${fw} of ${prodLabel()} totalled about USD ${M(tot)} across ${cur.n.size} countries${who}.`));
let gv=null,gw=null;
if(prv&&prv.v>0){gv=(cur.v/prv.v-1)*100;const gwTxt=(cur.w>0&&prv.w>0)?(gw=(cur.w/prv.w-1)*100,tr(`، والوزن ${pc(gw)}`,`, weight ${pc(gw)}`)):'';
F.push(tr(`التغير مقابل ${yc-1}: القيمة ${pc(gv)}${gwTxt}.`,`Change vs ${yc-1}: value ${pc(gv)}${gwTxt}.`))}
if(!CSEL&&L3.length>1){const sh=x=>tot?x[1].v/tot*100:0,t3=L3.slice(0,3).map(x=>`${x[0]} ${sh(x).toFixed(1)}%`).join('، ');
const t5=L3.slice(0,5).reduce((q,x)=>q+x[1].v,0)/tot*100,hh=L3.reduce((q,x)=>q+Math.pow(sh(x),2),0);
F.push(tr(`أكبر الدول: ${t3}. حصة أعلى 5 دول ${t5.toFixed(1)}%.`,`Top countries: ${t3.replace(/،/g,',')}. Top-5 share ${t5.toFixed(1)}%.`));
const lvl=hh>=2500?tr('مرتفع','high'):hh>=1500?tr('متوسط','moderate'):tr('منخفض','low');
F.push(tr(`مؤشر التركّز (HHI) = ${Math.round(hh)}: تركّز ${lvl} (حدود شائعة: 1500 و2500).`,`Concentration (HHI) = ${Math.round(hh)}: ${lvl} (common thresholds 1,500 and 2,500).`));
const top=L3[0],tp=sh(top),role=s==='egypt'?(fl==='M'?tr('الموردين','suppliers'):tr('الأسواق','markets')):tr('الدول','countries');
if(tp>=50)R.push(tr(`اعتماد مرتفع على ${top[0]} (${tp.toFixed(1)}% من ${fw}): يُنصح بتنويع ${role} وتقييم بدائل من الدول الأسرع نمواً أدناه، مع التحقق من الجودة والدرجة واللوجستيات.`,`High dependence on ${top[0]} (${tp.toFixed(1)}% of ${fw}): consider diversifying ${role} and assess alternatives among the fastest-growing countries below, checking grade, quality and logistics.`));
else if(hh>=2500)R.push(tr(`التركّز مرتفع بين ${role}: راقب مخاطر الإمداد والسياسات التجارية للدول الكبرى.`,`Concentration among ${role} is high: monitor supply and trade-policy risk in the largest countries.`));
else R.push(tr(`التركّز ${lvl}: القاعدة متنوعة نسبياً، ويكفي متابعة التغيرات السنوية.`,`Concentration is ${lvl}: the base is relatively diversified; tracking annual changes is enough.`))}
if(pn&&!CSEL){const d=[...cn.entries()].filter(([k])=>pn.has(k)).map(([k,o])=>[k,o.v-pn.get(k).v]).sort((a,b)=>b[1]-a[1]);
if(d.length>1){F.push(tr(`أكبر زيادة: ${d[0][0]} (${M(d[0][1])} دولار)، وأكبر انخفاض: ${d[d.length-1][0]} (${M(d[d.length-1][1])} دولار).`,`Largest increase: ${d[0][0]} (USD ${M(d[0][1])}); largest decline: ${d[d.length-1][0]} (USD ${M(d[d.length-1][1])}).`));
if(d[0][1]>0)R.push(tr(`تابع ${d[0][0]} كمصدر/سوق صاعد (الأعلى نمواً في ${yc}).`,`Watch ${d[0][0]} as a rising source/market (largest growth in ${yc}).`))}}
if(isCode(FCSEL)&&cur.w>0){const pr=cur.vw/cur.w;let tx=tr(`متوسط السعر المستنتج ${pr.toFixed(2)} دولار/كجم`,`implied average price USD ${pr.toFixed(2)}/kg`);
if(prv&&prv.w>0){const pp=(pr/(prv.vw/prv.w)-1)*100;tx+=tr(` (${pc(pp)} عن ${yc-1})`,` (${pc(pp)} vs ${yc-1})`);if(Math.abs(pp)>=15)R.push(tr(`تغيّر السعر المستنتج بأكثر من 15%: راجع شروط التسعير وقارنها بسعر LME قبل التعاقد.`,`Implied price moved by more than 15%: review pricing terms against the LME price before contracting.`))}
F.push(tx+'.');if(FCSEL.startsWith('7901'))F.push(tr('للمقارنة: سعر LME النقدي ≈ 3.53 دولار/كجم (3 ديسمبر 2026).','For reference: LME cash ≈ USD 3.53/kg (3 Dec 2026).'))}
if(prv&&gv!==null&&gw!==null){if(gv>0&&gw<gv-5)R.push(tr('نمو القيمة يفوق نمو الوزن: الزيادة مدفوعة بالسعر أكثر من الكمية.','Value grew faster than weight: the increase is price-driven more than volume-driven.'));
else if(gv>0&&gw>=gv-5)R.push(tr('نمو القيمة مصحوب بنمو مماثل في الوزن: الزيادة مدفوعة بالكمية.','Value growth is matched by weight growth: the increase is volume-driven.'))}
if(inc)R.push(tr(`السنة الأخيرة (${ys[ys.length-1]}) غير مكتملة التبليغ؛ اعتمدت ${yc} كآخر سنة مكتملة، ولا تقارن بالسنة الأخيرة.`,`The latest year (${ys[ys.length-1]}) is not fully reported; ${yc} is used as the last complete year. Do not compare against the latest year.`));
if(cur.w===0)R.push(tr('لا توجد أوزان مبلَّغ عنها لهذه الفلاتر؛ اعتمد على القيمة فقط.','No weights reported under these filters; rely on value only.'))
}else F.push(tr('لا توجد بيانات كافية بهذه الفلاتر.','Not enough data under these filters.'));
if(FCSEL==='__all'||FCSEL==='__mixed'||FCSEL==='283329'||FCSEL==='283090')R.push(tr('تتضمن هذه الاختيارات أكواداً مختلطة لا تعزل الزنك وحده؛ استخدم «الزنك الأساسي» لقراءة الزنك الخالص.','This selection includes mixed codes that do not isolate zinc; use "Core zinc" to read pure zinc.'));
const op=STK.opening||STK.total,cp=(op&&STK.cancelled!=null)?STK.cancelled/op*100:null,tl=[...STK.locations].sort((a,b)=>b.t-a.t)[0],ts=STK.locations.reduce((q,x)=>q+x.t,0);
F.push(tr(`مخزون LME العالمي ${f0(STK.total)} طن (${STK.total_asof}): الأكبر في ${tl.c} (${(tl.t/ts*100).toFixed(1)}%)، ${cp===null?'':'، والـ Warrants الملغاة '+cp.toFixed(1)+'%'}.`,`Global LME stock ${f0(STK.total)} t (${STK.total_asof}): largest in ${tl.c} (${(tl.t/ts*100).toFixed(1)}%)${cp===null?'':'; cancelled warrants '+cp.toFixed(1)+'%'}.`));
if(cp!==null)R.push(cp<5?tr('نسبة الملغاة منخفضة (<5%): ضغط السحب القريب من المخازن محدود حالياً.','Cancelled share is low (<5%): near-term drawdown pressure from warehouses is limited for now.'):cp>=10?tr('نسبة الملغاة مرتفعة (≥10%): توقع سحباً قريباً من المخازن وراقب علاوات الأسعار.','Cancelled share is high (≥10%): expect near-term drawdowns and watch price premiums.'):tr('نسبة الملغاة متوسطة: تابعها يومياً.','Cancelled share is moderate: track it daily.'));
(STK.notes[L]||[]).forEach(x=>N.push(x));
N.push(tr('البيانات إحصاءات جمركية على مستوى الدول فقط؛ لا تتضمن أسماء تجار أو مصنّعين.','The data are country-level customs statistics; they contain no trader or manufacturer names.'));
N.push(tr('تتأخر الدول في التبليغ لأشهر؛ والأرقام قابلة للمراجعة.','Countries report with a lag of months; figures can be revised.'));
N.push(tr('أوزان الأكسيد والخامات والرواسب إجمالية، وليست محتوى الزنك الصافي.','Weights for oxide, ores and residues are gross, not contained zinc.'));
N.push(tr('بيانات المرآة قد تختلف عن أرقام مصر (CIF/FOB وتوقيت التسجيل).','Mirror data may differ from Egypt\'s own figures (CIF/FOB, recording timing).'));
const put=(id,a)=>{$(id).innerHTML=a.map(x=>'<li>'+esc(x)+'</li>').join('')};put('iF',F);put('iR',R.length?R:[tr('لا توجد توصيات خاصة بهذه الفلاتر.','No specific recommendations for these filters.')]);put('iN',N)}
function drawStocks(tc,gc,pal){const t=T[L],loc=[...STK.locations].sort((a,b)=>b.t-a.t),ts=loc.reduce((q,x)=>q+x.t,0),op=STK.opening||STK.total,cp=(op&&STK.cancelled!=null)?STK.cancelled/op*100:null,nt=v=>v==null?'—':f0(v)+' t';
$('stkSub').textContent=tr(`الإجمالي: ${STK.total_asof} | الدرجات والـ Warrants: ${STK.split_asof} | التوزيع حسب البلد: ${STK.loc_asof} | المصادر: ${STK.sources.join('؛ ')}`,`Total: ${STK.total_asof} | Warrants split: ${STK.split_asof} | By country: ${STK.loc_asof} | Sources: ${STK.sources.join('; ')}`);
$('stkKp').innerHTML=[[t.stk_tot,nt(STK.total)],[t.stk_open,nt(STK.opening)],[t.stk_live,nt(STK.live)],[t.stk_can,nt(STK.cancelled)],[t.stk_cp,cp===null?'—':cp.toFixed(1)+'%']].map(k=>`<div class="k"><span>${k[0]}</span><div>${k[1]}</div></div>`).join('');
const hasCap=loc.some(x=>x.cap_t);const ds=[{label:t.sth2,data:loc.map(x=>x.t),backgroundColor:pal[0]}];if(hasCap)ds.push({label:t.stk_cap,data:loc.map(x=>x.cap_t||0),backgroundColor:pal[2]});
const ax={ticks:{color:tc},grid:{color:gc}};
mk('c3',{type:'bar',data:{labels:loc.map(x=>x.c),datasets:ds},options:{indexAxis:'y',responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:t.stk_c1,color:cv('--tx')},legend:{display:hasCap,labels:{color:tc}}},scales:{x:ax,y:ax}}});
$('stkTb').innerHTML='<table><tr><th>'+t.sth1+'</th><th>'+t.sth2+'</th><th>'+t.sth3+'</th><th>'+t.sth4+'</th><th>'+t.sth5+'</th><th>'+t.sth6+'</th></tr>'+loc.map(x=>`<tr><td>${esc(x.c)}</td><td>${f0(x.t)}</td><td>${(x.t/ts*100).toFixed(1)}</td><td>${x.cap_sqm?'≥ '+f0(x.cap_sqm):'—'}</td><td>${x.cap_t?f0(x.cap_t):'—'}</td><td>${x.cap_t?(x.t/x.cap_t*100).toFixed(1)+'%':'—'}</td></tr>`).join('')+'</table>';
$('stkNt').textContent=t.stk_nt}
function draw(){const t=T[L];if(!D.length){$('tb').textContent=t.nodata;return}
const s=$('fs').value,fl=$('ff').value,y=$('fy').value,c=$('fc').value;if(c!==FCSEL){FCSEL=c;PREVP=null}
const bySrc=D.filter(r=>r.s===s&&r.fl===fl&&r.pc!==0),baseP=bySrc.filter(r=>inSel(r,FCSEL)),base=CSEL?baseP.filter(r=>r.pn===CSEL):baseP,iy=a=>a.filter(r=>!y||r.y==y);
const chips=[];if(FCSEL!=='__core')chips.push(['p',t.chp+': '+prodLabel()]);if(CSEL)chips.push(['c',t.chc+': '+CSEL]);if(y)chips.push(['y',t.chy+': '+y]);
$('chips').innerHTML=chips.map(x=>`<span class="chip" data-k="${x[0]}">${esc(x[1])}</span>`).join('');
const agg=sumBy(iy(base),r=>r.pn),L2=[...agg.entries()].sort((a,b)=>b[1].v-a[1].v),tot=L2.reduce((q,x)=>q+x[1].v,0),tw=L2.reduce((q,x)=>q+x[1].w,0),vw=L2.reduce((q,x)=>q+x[1].vw,0),t5=L2.slice(0,5).reduce((q,x)=>q+x[1].v,0);
$('kp').innerHTML=[[t.k1,f0(tot)],[t.k2,f0(tw/1000)],[t.k3,tw?(vw/tw).toFixed(2):'—'],[t.k4,L2.length],[t.k5,tot?(t5/tot*100).toFixed(1)+'%':'—']].map(k=>`<div class="k"><span>${k[0]}</span><div>${k[1]}</div></div>`).join('');
const tc=cv('--mt'),gc=cv('--bd'),tx=cv('--tx'),pal=PAL[TH];
if(window.Chart){Chart.defaults.font.family=getComputedStyle(document.body).fontFamily;Chart.defaults.color=tc}
const ax={ticks:{color:tc},grid:{color:gc}},yrs=[...new Set(base.map(r=>r.y))].sort(),oc=TH==='dark'?'#4A4953':'#CDC3AF';
let ds,ttl;
if(CSEL){const pr=[...sumBy(base,r=>r.c).entries()].sort((a,b)=>b[1].v-a[1].v).slice(0,8).map(x=>x[0]);
ds=pr.map((p,i)=>({label:p,backgroundColor:pal[i],data:yrs.map(Y=>base.filter(r=>r.y===Y&&r.c===p).reduce((q,r)=>q+r.v,0))}));
ds.push({label:t.oth,backgroundColor:oc,data:yrs.map(Y=>base.filter(r=>r.y===Y&&!pr.includes(r.c)).reduce((q,r)=>q+r.v,0))});ttl=t.c1p}
else{const top=L2.slice(0,8).map(x=>x[0]);
ds=top.map((p,i)=>({label:p,backgroundColor:pal[i],data:yrs.map(Y=>base.filter(r=>r.y===Y&&r.pn===p).reduce((q,r)=>q+r.v,0))}));
ds.push({label:t.oth,backgroundColor:oc,data:yrs.map(Y=>base.filter(r=>r.y===Y&&!top.includes(r.pn)).reduce((q,r)=>q+r.v,0))});ttl=t.c1}
mk('c1',{type:'bar',data:{labels:yrs,datasets:ds},options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:ttl,color:tx},legend:{labels:{color:tc}}},scales:{x:{...ax,stacked:true},y:{...ax,stacked:true}}}});
const cAll=[...sumBy(iy(baseP),r=>r.pn).entries()].sort((a,b)=>b[1].v-a[1].v),cTot=cAll.reduce((q,x)=>q+x[1].v,0),t10=cAll.slice(0,10);
mk('c2',{type:'bar',data:{labels:t10.map(x=>x[0]),datasets:[{data:t10.map(x=>x[1].v),backgroundColor:t10.map(x=>CSEL&&x[0]!==CSEL?oc:pal[0])}]},options:{indexAxis:'y',responsive:true,maintainAspectRatio:false,onClick:(e,els)=>{if(els.length)togC(t10[els[0].index][0])},plugins:{legend:{display:false},title:{display:true,text:t.c2,color:tx}},scales:{x:ax,y:ax}}});
$('tb').innerHTML='<table><tr><th>'+t.th1+'</th><th>'+t.th2+'</th><th>'+t.th3+'</th><th>'+t.th4+'</th><th>'+t.th5+'</th></tr>'+cAll.map(x=>`<tr data-c="${esc(x[0])}" class="${x[0]===CSEL?'sel':''}"><td>${esc(x[0])}</td><td>${f0(x[1].v)}</td><td>${x[1].w?f0(x[1].w/1000):'—'}</td><td>${cTot?(x[1].v/cTot*100).toFixed(1):0}</td><td>${x[1].w?(x[1].vw/x[1].w).toFixed(2):'—'}</td></tr>`).join('')+'</table>';
$('nt').textContent=(t['n_'+s]||'')+' '+t.n_prod;
const cm=sumBy(iy(bySrc.filter(r=>!CSEL||r.pn===CSEL)),r=>r.c),rTot=[...cm.values()].reduce((q,o)=>q+o.v,0);
$('rf').innerHTML='<table><tr><th>'+t.rc+'</th><th>'+t.rd+'</th><th>'+t.rg+'</th><th>'+t.th2+'</th><th>'+t.th4+'</th></tr>'+CAT.map(c=>{const o=cm.get(c.c)||{v:0};return `<tr data-p="${c.c}" class="${c.c===FCSEL?'sel':''}"><td>${c.c}</td><td>${esc(c[L])}</td><td>${t.grp[c.g]}</td><td>${f0(o.v)}</td><td>${rTot?(o.v/rTot*100).toFixed(1):0}</td></tr>`}).join('')+'</table>';
insights(base,s,fl);drawStocks(tc,gc,pal)}
['fs','ff','fc','fy'].forEach(i=>$(i).onchange=draw);
$('lg').onclick=()=>setLang(L==='ar'?'en':'ar');
$('th').onclick=()=>setTheme(TH==='dark'?'light':'dark');
$('cl').onclick=clearAll;
$('tb').onclick=e=>{const r=e.target.closest('tr[data-c]');if(r)togC(r.dataset.c)};
$('rf').onclick=e=>{const r=e.target.closest('tr[data-p]');if(r)selProd(r.dataset.p)};
$('chips').onclick=e=>{const k=e.target.dataset.k;if(k==='p'){FCSEL=PREVP||'__core';PREVP=null;sync()}else if(k==='c'){CSEL='';draw()}else if(k==='y'){$('fy').value='';draw()}};
document.documentElement.dataset.theme=TH;
setLang(L);
if(document.fonts&&document.fonts.ready)document.fonts.ready.then(draw);
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--freq", choices=["A", "M"], default="A")
    ap.add_argument("--start", type=int, help="سنة البداية (الافتراضي: قبل 6 سنوات)")
    ap.add_argument("--codes", default=DEFAULT_CODES)
    ap.add_argument("--mirror", action="store_true")
    ap.add_argument("--no-world", action="store_true", help="تخطَّ بيانات كل دول العالم")
    ap.add_argument("--preview", action="store_true", help="بدون مفتاح، 500 سجل/طلب")
    ap.add_argument("--out", default="output")
    ap.add_argument("--render-only", action="store_true", help="أعد بناء HTML من CSV دون سحب")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    csv = out / "egypt_zinc.csv"

    if not a.render_only:
        raw = fetch_all(a)
        if len(raw):
            store = merge_store(clean(raw), csv)
            store.to_csv(csv, index=False)
            print(f"تم الحفظ: {csv} ({len(store)} سجل)")
    if not csv.exists():
        sys.exit("لا توجد بيانات محفوظة بعد.")
    df = pd.read_csv(csv, dtype={"cmdCode": str})
    build_html(df, out / "index.html")
    print(f"اللوحة جاهزة: {out / 'index.html'}")


if __name__ == "__main__":
    main()
