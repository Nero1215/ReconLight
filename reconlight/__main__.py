import argparse
import html
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from .core import InputError, reconcile


def money(cents):
    sign = "-" if cents < 0 else ""
    units, remainder = divmod(abs(cents), 100)
    return f"{sign}{units:,}.{remainder:02d}"


def render(result):
    esc = html.escape
    rows = []
    for item in result["results"]:
        values = [item["reference"], item["status"].replace("_", " ")]
        for side in ("source", "settlement"):
            values.append("; ".join(f"line {r['line']}: {r['day']} · {money(r['cents'])} CAD"
                                    for r in item[side]) or "—")
        rows.append('<tr data-status="' + item["status"] + '">' +
                    "".join("<td>" + esc(value) + "</td>" for value in values) + "</tr>")
    cards = "".join(f'<article><small>{esc(key.replace("_", " "))}</small><strong>{value}</strong></article>'
                    for key, value in sorted(result["counts"].items()))
    return """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ReconLight · Reconciliation report</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f2fa;color:#252334;font:16px system-ui,sans-serif}
main{max-width:1250px;margin:auto;padding:48px 24px}header{display:flex;justify-content:space-between;gap:20px;align-items:center}
h1{font-size:40px;margin:8px 0}h2{font-size:20px}p{color:#625e72;line-height:1.6}.eyebrow{color:#67508e;letter-spacing:2px;font-size:12px;font-weight:700}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:14px;margin:30px 0}article,.panel{background:white;border:1px solid #ded9e9;border-radius:16px;padding:20px}
small{display:block;text-transform:capitalize;color:#655d74}strong{display:block;font-size:30px;margin-top:8px}.panel{margin:20px 0}.table-wrap{overflow:auto}
table{border-collapse:collapse;width:100%;min-width:650px}th,td{text-align:left;padding:16px 12px;border-bottom:1px solid #ece8f3;font-size:14px}th{color:#625872}tr[data-status=matched]{color:#32684e}
select{font:inherit;border:1px solid #c8bdd9;border-radius:8px;padding:9px;background:white}code{overflow-wrap:anywhere;font-size:12px}footer{font-size:12px;color:#766d83} @media(max-width:600px){main{padding:24px 14px}header{display:block}h1{font-size:32px}}
</style><main><header><div><div class="eyebrow">RECONLIGHT / LOCAL DATA TOOL</div><h1>Every difference, explained.</h1>
<p>Two CSV files. One traceable reconciliation.<br>Synthetic demo data · CAD only · no bank connection</p></div><div>""" + f"<small>RUN</small><strong>#{result['run']['id']:04}</strong>" + """</div></header>
<section class="cards">""" + cards + f"""</section><section class="panel"><h2>Control totals</h2>
<p>Source <b>{money(result['totals']['source'])} CAD</b> · Settlement <b>{money(result['totals']['settlement'])} CAD</b> · Difference (settlement − source) <b>{money(result['difference_cents'])} CAD</b></p>
<p>Totals include duplicate rows. Duplicate references are quarantined from matching; equal totals alone do not prove reconciliation.</p></section>""" + """
<section class="panel"><header><h2>Reference review</h2><label>Show <select id="filter"><option value="all">All references</option><option value="exceptions">Exceptions only</option><option value="matched">Matched only</option></select></label></header>
<div class="table-wrap"><table><thead><tr><th>Reference</th><th>Result</th><th>Source evidence</th><th>Settlement evidence</th></tr></thead><tbody>""" + "".join(rows) + """</tbody></table></div><p id="empty" hidden>No references in this view.</p></section>
<section class="panel"><h2>Source fingerprint</h2><p>SHA-256 of the original bytes; an exact ordered file-pair retry reuses its run.</p>""" + "<code>Source: " + esc(result["run"]["source_hash"]) + "<br>Settlement: " + esc(result["run"]["settlement_hash"]) + "</code></section>" + """
<footer>Local snapshot · exact reference matching · no tolerance or fuzzy matching · dates must match</footer></main>
<script>document.querySelector('#filter').addEventListener('change',e=>{let shown=0;document.querySelectorAll('tbody tr').forEach(r=>{r.hidden=e.target.value==='exceptions'?r.dataset.status==='matched':e.target.value==='matched'?r.dataset.status!=='matched':false;if(!r.hidden)shown++});document.querySelector('#empty').hidden=shown>0});</script></html>"""


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False, newline="\n") as stream:
            name = stream.name
            stream.write(text)
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reconcile two CAD CSV files into SQLite and a local report")
    parser.add_argument("source", type=Path)
    parser.add_argument("settlement", type=Path)
    parser.add_argument("--database", type=Path, default=Path("data/reconlight.db"))
    parser.add_argument("--output", type=Path, default=Path("reports/latest.html"))
    args = parser.parse_args(argv)
    # Never overwrite either input or the database with the generated report.
    paths = [p.resolve() for p in (args.source, args.settlement, args.database, args.output)]
    if len(set(paths)) != 4:
        parser.error("Source, settlement, database and output must be four distinct paths")
    try:
        result, created = reconcile(args.database, args.source, args.settlement)
        atomic_write(args.output, render(result))
        print(json.dumps(dict(run_id=result["run"]["id"], created=created,
                              counts=result["counts"], report=str(args.output))))
        return 0
    except (InputError, OSError, sqlite3.Error) as exc:
        parser.exit(2, f"Error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
