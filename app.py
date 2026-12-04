#!/usr/bin/env python3
"""A股板块轮动雷达 — 零依赖本地网页工具。

数据来源：东方财富行业板块公开接口（免 key、免登录），接口不稳定时
自动兜底新浪财经行业板块。仅供盘后复盘参考，不构成投资建议。

用法：python3 app.py [--port 8767]，浏览器打开 http://127.0.0.1:8767
"""
import argparse
import json
import re
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

STATIC = Path(__file__).parent / "static"
_cache = {}  # key -> (ts, payload)

EM_URL = ("https://push2.eastmoney.com/api/qt/clist/get?pn={pn}&pz=100&po=1&np=1"
          "&fltt=2&invt=2&fid=f3&fs=m:90+t:2"
          "&fields=f12,f14,f3,f62,f104,f105,f128,f136")
SINA_URL = "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php"


def fetch_text(url, timeout=6, encoding="utf-8", referer=None):
    headers = {"User-Agent": "Mozilla/5.0"}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode(encoding, "ignore")


def fetch_json(url, timeout=6):
    return json.loads(fetch_text(url, timeout=timeout))


def num(v):
    """东方财富无数据时返回 '-' 之类的字符串，统一转成 float 或 None。"""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_eastmoney():
    """东方财富行业板块：该接口偶发 502，最多重试 3 次（短退避）。"""
    last_err = None
    for attempt in range(3):
        try:
            rows, total = [], None
            pn = 1
            while True:
                data = fetch_json(EM_URL.format(pn=pn))
                d = data.get("data") or {}
                if total is None:
                    total = d.get("total") or 0
                diff = d.get("diff") or []
                rows.extend(diff)
                if not diff or len(rows) >= total or pn >= 3:
                    break
                pn += 1
            if not rows:
                raise ValueError("东方财富返回空数据")
            out = []
            for r in rows:
                pct = num(r.get("f3"))
                if pct is None:
                    continue
                out.append({
                    "name": r.get("f14") or "-",
                    "pct": round(pct, 2),
                    "net_inflow": num(r.get("f62")),       # 主力净流入(元)
                    "up_count": r.get("f104") if isinstance(r.get("f104"), int) else None,
                    "down_count": r.get("f105") if isinstance(r.get("f105"), int) else None,
                    "leader": r.get("f128") or None,        # 领涨股名称
                })
            if out:
                return out
            raise ValueError("东方财富数据解析为空")
        except Exception as e:
            last_err = e
            if attempt < 2:
                time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"东方财富接口失败: {last_err}")


def fetch_sina():
    """新浪行业板块兜底：JS 变量里是逗号分隔字段，只有名称/涨跌幅/领涨股。"""
    text = fetch_text(SINA_URL, encoding="gbk", referer="https://finance.sina.com.cn")
    out = []
    for m in re.finditer(r'"[^"]+":"([^"]+)"', text):
        f = m.group(1).split(",")
        if len(f) < 13:
            continue
        pct = num(f[5])
        if pct is None:
            continue
        out.append({
            "name": f[1],
            "pct": round(pct, 2),
            "net_inflow": None,
            "up_count": None,
            "down_count": None,
            "leader": f[12] or None,
        })
    if not out:
        raise ValueError("新浪数据解析为空")
    return out


def sectors_payload():
    now = time.time()
    hit = _cache.get("sectors")
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        sectors, source = fetch_eastmoney(), "东方财富"
    except Exception:
        sectors, source = fetch_sina(), "新浪财经（兜底）"
    sectors.sort(key=lambda s: -s["pct"])
    payload = {
        "sectors": sectors,
        "source": source,
        "fetched_at": datetime.now().strftime("%H:%M:%S"),
    }
    _cache["sectors"] = (now, payload)
    return payload


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/api/sectors":
            try:
                payload = sectors_payload()
                self._send(200, json.dumps(payload, ensure_ascii=False), "application/json")
            except Exception as e:
                self._send(502, json.dumps({"error": f"数据源暂时不可用: {e}"}, ensure_ascii=False),
                           "application/json")
            return
        path = STATIC / ("index.html" if u.path in ("/", "") else u.path.lstrip("/"))
        if path.is_file() and STATIC in path.parents:
            ctype = "text/html" if path.suffix == ".html" else "application/octet-stream"
            self._send(200, path.read_bytes(), ctype)
            return
        self._send(404, "not found", "text/plain")

    def _send(self, code, body, ctype):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8767)
    args = ap.parse_args()
    print(f"板块轮动雷达已启动: http://127.0.0.1:{args.port}")
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
