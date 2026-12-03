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
# 7901..7907: الزنك المعدني ومصنوعاته | 790111/790112/790120: تفصيل 7901 (سبائك نقية/أقل نقاءً/سبائك زنك)
# 2817: أكسيد الزنك | 2608: خامات الزنك | 262011/262019: رواسب ورماد الزنك
DEFAULT_CODES = ("7901,7902,7903,7904,7905,7907,790111,790112,790120,"
                 "2817,2608,262011,262019")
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
        out.append({
            "s": r.source, "p": str(r.period), "y": int(r.refYear) if r.refYear else int(str(r.period)[:4]),
            "fl": "M" if (r.flowCode == "M" or mirror) else "X",
            "c": str(r.cmdCode), "cd": str(r.cmdDesc),
            "pc": int(r.partnerCode if not mirror else r.reporterCode),
            "pn": str(r.reporterDesc if mirror else r.partnerDesc),
            "v": round(float(r.primaryValue), 2), "w": round(float(r.netWgt), 2)})
    return out


def build_html(df, path):
    html = TEMPLATE.replace("__DATA__", json.dumps(records(df), ensure_ascii=False)) \
                   .replace("__UPDATED__", dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    path.write_text(html, encoding="utf-8")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Zinc Trade | تجارة الزنك</title>
<style>
:root{--bg:#f6f7f9;--cd:#fff;--tx:#1a1d21;--mt:#6b7280;--bd:#e3e6ea;--ac:#1f6feb}
@media(prefers-color-scheme:dark){:root{--bg:#14161a;--cd:#1d2026;--tx:#e8eaed;--mt:#9aa0a6;--bd:#2d3138;--ac:#6ea8fe}}
body{margin:0;background:var(--bg);color:var(--tx);font-family:system-ui,"Segoe UI",Tahoma,sans-serif}
.w{max-width:1200px;margin:auto;padding:16px}.tp{display:flex;justify-content:space-between;align-items:center;gap:10px}
h1{font-size:21px;margin:0}.s{color:var(--mt);font-size:12px;margin:4px 0 12px}
.b,.p{background:var(--cd);border:1px solid var(--bd);border-radius:10px;padding:12px;margin-bottom:12px}
.b{display:flex;flex-wrap:wrap;gap:10px}label{font-size:12px;color:var(--mt);display:flex;flex-direction:column;gap:3px}
select{background:var(--bg);color:var(--tx);border:1px solid var(--bd);border-radius:6px;padding:6px}
#lg{background:var(--ac);color:#fff;border:0;border-radius:6px;padding:7px 14px;font-weight:600;cursor:pointer}
.kp{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:12px}
.k{background:var(--cd);border:1px solid var(--bd);border-radius:10px;padding:10px}.k span{font-size:12px;color:var(--mt)}.k div{font-size:20px;font-weight:700;direction:ltr;text-align:start}
.g{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:12px}.cv{height:300px;position:relative}
.tb{overflow:auto;max-height:460px}
table{border-collapse:collapse;width:100%;font-size:12px;direction:ltr}th,td{padding:5px 8px;border-bottom:1px solid var(--bd);text-align:right}th:first-child,td:first-child{text-align:left}
th{position:sticky;top:0;background:var(--cd)}
.n{font-size:12px;color:var(--mt);margin-top:8px}
</style></head><body><div class="w">
<div class="tp"><h1 data-i="ti"></h1><button id="lg"></button></div>
<div class="s"><span data-i="upd"></span> __UPDATED__ &mdash; <span data-i="sub"></span></div>
<div class="b">
<label><span data-i="src"></span><select id="fs"></select></label>
<label><span data-i="flow"></span><select id="ff"></select></label>
<label><span data-i="prod"></span><select id="fc"></select></label>
<label><span data-i="yr"></span><select id="fy"></select></label></div>
<div class="kp" id="kp"></div>
<div class="g"><div class="p"><div class="cv"><canvas id="c1"></canvas></div></div><div class="p"><div class="cv"><canvas id="c2"></canvas></div></div></div>
<div class="p"><div class="tb" id="tb"></div><div class="n" id="nt"></div></div>
</div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<script>
const D=__DATA__,$=i=>document.getElementById(i),f0=n=>Math.round(n).toLocaleString('en-US'),CH={};
const esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pal=['#1f6feb','#e5534b','#2da44e','#d29922','#8250df','#0ea5a4','#db61a2','#6e7781','#bf8700'];
const T={
ar:{ti:'تجارة الزنك: دراسة دولية وتفصيل مصر (UN Comtrade)',upd:'آخر تحديث للوحة:',sub:'القيم بالدولار الأمريكي، والأوزان من حقل الوزن الصافي حين يُبلَّغ.',src:'المصدر',flow:'الاتجاه',prod:'المنتج',yr:'السنة',
s_world:'عالمي: إجمالي كل دولة مع العالم',s_egypt:'مصر: حسب الدولة الشريكة',s_mirror:'مصر: بيانات المرآة (الشركاء → مصر)',imp:'واردات',exp:'صادرات',allp:'كل منتجات الزنك (بدون التفاصيل الفرعية)',pm:'الزنك المعدني ومصنوعاته (فصل 79)',n_prod:'ملاحظة: أوزان أكسيد الزنك والخامات والرواسب هي أوزان إجمالية وليست محتوى الزنك الصافي. الأكواد 790111 و790112 و790120 تفصيل داخل 7901 ولا تُجمع مرتين.',ally:'كل السنوات',
k1:'إجمالي القيمة (USD)',k2:'الوزن الصافي (طن)',k3:'متوسط السعر (USD/كجم)',k4:'عدد الدول',k5:'حصة أعلى 5 دول',
c1:'القيمة السنوية حسب الدولة (USD)',c2:'أعلى 10 دول (الفترة المختارة)',oth:'أخرى',th1:'الدولة',th2:'القيمة USD',th3:'الوزن (طن)',th4:'الحصة %',th5:'USD/كجم',
n_world:'كل دولة تُبلِّغ بتجارتها الإجمالية مع العالم، ولا تُجمع بالضرورة أرقام الواردات مع الصادرات لتتطابق (CIF/FOB وتوقيت التسجيل). الدول التي لم تُبلِّغ بعد عن سنة معينة لا تظهر فيها، فلا تقارن السنة الأخيرة بغيرها قبل اكتمال التبليغ.',
n_egypt:'أرقام مصر كما أبلغت بها الجهات المصرية، حسب الدولة الشريكة.',n_mirror:'بيانات المرآة: ما أبلغت به الدول الشريكة كصادرات إلى مصر؛ قد تختلف عن أرقام مصر (CIF/FOB وتوقيت التسجيل).',nodata:'لا توجد بيانات بعد.',lg:'English'},
en:{ti:'Zinc Trade: Global Study & Egypt Detail (UN Comtrade)',upd:'Dashboard last updated:',sub:'Values in US dollars; weights from the net-weight field where reported.',src:'Source',flow:'Flow',prod:'Product',yr:'Year',
s_world:'World: each country\'s total with the world',s_egypt:'Egypt: by partner country',s_mirror:'Egypt: mirror data (partners → Egypt)',imp:'Imports',exp:'Exports',allp:'All zinc products (excl. sub-details)',pm:'Zinc metal & articles (Ch. 79)',n_prod:'Note: weights for zinc oxide, ores and residues are gross weights, not contained zinc. Codes 790111, 790112 and 790120 are a breakdown inside 7901 and are not double counted.',ally:'All years',
k1:'Total value (USD)',k2:'Net weight (tonnes)',k3:'Avg price (USD/kg)',k4:'Countries',k5:'Top-5 share',
c1:'Annual value by country (USD)',c2:'Top 10 countries (selected period)',oth:'Other',th1:'Country',th2:'Value USD',th3:'Weight (t)',th4:'Share %',th5:'USD/kg',
n_world:'Each country reports its own total trade with the world. Imports and exports will not necessarily reconcile (CIF/FOB, recording timing). Countries that have not yet reported for a year are missing from it, so do not compare the latest year with earlier ones until reporting is complete.',
n_egypt:'Egypt figures as reported by Egypt, by partner country.',n_mirror:'Mirror data: what partner countries reported as exports to Egypt; may differ from Egypt\'s own figures (CIF/FOB, recording timing).',nodata:'No data yet.',lg:'العربية'}};
let FCSEL='__m';const CHILD=['790111','790112','790120'],METAL=['7901','7902','7903','7904','7905','7907'];
const inSel=(r,c)=>c==='__m'?METAL.includes(r.c):c===''?!CHILD.includes(r.c):r.c===c;
let L='ar';try{L=localStorage.getItem('lang')||'ar'}catch(e){}
function fill(id,pairs,val){const s=$(id);s.innerHTML='';pairs.forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;s.appendChild(o)});
s.value=pairs.some(p=>String(p[0])===String(val))?val:(pairs[0]?pairs[0][0]:'')}
function setLang(l){L=l;try{localStorage.setItem('lang',l)}catch(e){}
document.documentElement.lang=l;document.documentElement.dir=l==='ar'?'rtl':'ltr';
document.querySelectorAll('[data-i]').forEach(e=>e.textContent=T[l][e.dataset.i]);$('lg').textContent=T[l].lg;
const k={fs:$('fs').value||'world',ff:$('ff').value||'M',fc:FCSEL,fy:$('fy').value||''},t=T[l];
const cs=[...new Map(D.map(r=>[r.c,r.cd])).entries()].sort(),ys=[...new Set(D.map(r=>r.y))].sort().reverse();
fill('fs',['world','egypt','mirror'].filter(s=>D.some(r=>r.s===s)).map(s=>[s,t['s_'+s]]),k.fs);
fill('ff',[['M',t.imp],['X',t.exp]],k.ff);
fill('fc',[['__m',t.pm],['',t.allp]].concat(cs.map(c=>[c[0],c[0]+' - '+c[1]])),k.fc);
fill('fy',[['',t.ally]].concat(ys.map(y=>[String(y),String(y)])),k.fy);
draw()}
function mk(id,c){if(CH[id])CH[id].destroy();CH[id]=new Chart($(id),c)}
function draw(){const t=T[L];if(!D.length){$('tb').textContent=t.nodata;return}
const s=$('fs').value,fl=$('ff').value,c=$('fc').value,y=$('fy').value;FCSEL=c;
const base=D.filter(r=>r.s===s&&r.fl===fl&&inSel(r,c)&&r.pc!==0);
const rows=base.filter(r=>!y||r.y==y);
const agg=new Map();rows.forEach(r=>{const o=agg.get(r.pn)||{v:0,w:0,vw:0};o.v+=r.v;o.w+=r.w;if(r.w>0)o.vw+=r.v;agg.set(r.pn,o)});
const L2=[...agg.entries()].sort((a,b)=>b[1].v-a[1].v),tot=L2.reduce((q,x)=>q+x[1].v,0),tw=L2.reduce((q,x)=>q+x[1].w,0),vw=L2.reduce((q,x)=>q+x[1].vw,0);
const t5=L2.slice(0,5).reduce((q,x)=>q+x[1].v,0);
$('kp').innerHTML=[[t.k1,f0(tot)],[t.k2,f0(tw/1000)],[t.k3,tw?(vw/tw).toFixed(2):'—'],[t.k4,L2.length],[t.k5,tot?(t5/tot*100).toFixed(1)+'%':'—']].map(k=>`<div class="k"><span>${k[0]}</span><div>${k[1]}</div></div>`).join('');
const top=L2.slice(0,8).map(x=>x[0]),yrs=[...new Set(base.map(r=>r.y))].sort(),tc='#9aa0a6';
const ds=top.map((p,i)=>({label:p,backgroundColor:pal[i],data:yrs.map(Y=>base.filter(r=>r.y===Y&&r.pn===p).reduce((q,r)=>q+r.v,0))}));
ds.push({label:t.oth,backgroundColor:'#9aa0a6',data:yrs.map(Y=>base.filter(r=>r.y===Y&&!top.includes(r.pn)).reduce((q,r)=>q+r.v,0))});
mk('c1',{type:'bar',data:{labels:yrs,datasets:ds},options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:t.c1,color:tc},legend:{labels:{color:tc}}},scales:{x:{stacked:true,ticks:{color:tc}},y:{stacked:true,ticks:{color:tc}}}}});
const t10=L2.slice(0,10);
mk('c2',{type:'bar',data:{labels:t10.map(x=>x[0]),datasets:[{data:t10.map(x=>x[1].v),backgroundColor:'#1f6feb'}]},options:{indexAxis:'y',responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},title:{display:true,text:t.c2,color:tc}},scales:{x:{ticks:{color:tc}},y:{ticks:{color:tc}}}}});
$('tb').innerHTML='<table><tr><th>'+t.th1+'</th><th>'+t.th2+'</th><th>'+t.th3+'</th><th>'+t.th4+'</th><th>'+t.th5+'</th></tr>'+L2.map(x=>`<tr><td>${esc(x[0])}</td><td>${f0(x[1].v)}</td><td>${x[1].w?f0(x[1].w/1000):'—'}</td><td>${tot?(x[1].v/tot*100).toFixed(1):0}</td><td>${x[1].w?(x[1].vw/x[1].w).toFixed(2):'—'}</td></tr>`).join('')+'</table>';
$('nt').textContent=(t['n_'+s]||'')+' '+t.n_prod}
['fs','ff','fc','fy'].forEach(i=>$(i).onchange=draw);
$('lg').onclick=()=>setLang(L==='ar'?'en':'ar');
setLang(L);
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
