"""One-off: ids + final/actual tables for every podzim 2026 division, raw HTML kept."""
import json, re, sys, time, pathlib
import requests
H = {"User-Agent": "psmf-pitch-measure/1.0 (personal league prep)"}
B = "https://www.psmf.cz"
out = pathlib.Path("probe"); out.mkdir(exist_ok=True)
for page in ["vyveska/propozice-souteze-pro-hl/", "vyveska/propozice-souteze-pro-vl/",
             "vyveska/propozice-souteze-pro-svl/", "vyveska/propozice-pro-uvl/"]:
    (out / (page.strip("/").split("/")[-1] + ".html")).write_text(requests.get(f"{B}/{page}", headers=H, timeout=30).text)
    time.sleep(0.5)
res = {}
for comp in ["hanspaulska-liga", "veteranska-liga", "superveteranska-liga", "ultraveteranska-liga"]:
    season = f"2026-{comp}-podzim"
    arch = json.loads(pathlib.Path(f"data/archive/{season}.json").read_text())
    divs = sorted({d for d in arch.values() if re.fullmatch(r"\d+-[a-z]", d)})
    html = requests.get(f"{B}/souteze/{season}/{divs[0]}/", headers=H, timeout=30).text
    (out / f"{season}-{divs[0]}.html").write_text(html)
    urls = re.findall(r'data-url="([^"]*cmd=tables[^"]*)"', html)
    res[season] = {"divs": divs, "urls": urls}
    m = re.search(r"cmd=tables[^\"]*type=final", " ".join(urls))
    q = dict(p.split("=", 1) for p in m.group(0).split("&") if "=" in p) if m else {}
    for d in divs:
        lvl, letter = d.split("-")
        for typ in ("final", "actual"):
            u = (f"{B}/souteze/{season}/{d}/?cmd=tables&competition={q.get('competition')}&year={q.get('year')}"
                 f"&season={q.get('season')}&league={lvl}&group_id={ord(letter)-96}&type={typ}")
            body = requests.get(u, headers=H, timeout=30).text
            (out / f"{season}-{d}-{typ}.txt").write_text(body)
            time.sleep(0.4)
(out / "index.json").write_text(json.dumps(res, indent=1))
print(json.dumps(res, indent=1)[:3000])
