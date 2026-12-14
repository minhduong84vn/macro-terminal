import csv
import io
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

HEADERS = {"User-Agent": "Mozilla/5.0 (MacroGeopoliticalTerminalETL/3.0)"}


def fetch_text(url, timeout=25):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def fetch_json(url, timeout=25):
    return json.loads(fetch_text(url, timeout=timeout))


def post_json(url, payload_dict, timeout=25):
    data = json.dumps(payload_dict).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={**HEADERS, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def fetch_fred_series(series_id, limit=24):
    """Tải chuỗi dữ liệu trực tiếp từ FRED CSV (không bị chặn CORS)."""
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    raw = fetch_text(url)
    reader = csv.reader(io.StringIO(raw))
    next(reader, None)
    rows = []
    for row in reader:
        if len(row) >= 2 and row[1] not in ("", "."):
            try:
                rows.append((row[0].strip(), float(row[1])))
            except ValueError:
                continue
    return rows[-limit:] if limit else rows


def fetch_bls_v2(series_ids, start_year="2025", end_year="2026"):
    """Gọi API công khai v2 của Cục Thống kê Lao động Mỹ (BLS) không cần khóa."""
    url = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
    res = post_json(
        url,
        {"seriesid": series_ids, "startyear": start_year, "endyear": end_year},
    )
    out = {}
    for s in res.get("Results", {}).get("series", []):
        sid = s.get("seriesID")
        # Sắp xếp tăng dần theo năm và kỳ (M01..M12)
        items = sorted(
            [d for d in s.get("data", []) if d.get("period", "").startswith("M")],
            key=lambda x: (x.get("year", ""), x.get("period", "")),
        )
        out[sid] = [
            (f"{d['year']}-{d['period'][1:]}", float(d["value"])) for d in items
        ]
    return out


def fetch_cftc_cot(market_code, limit=156):
    """Lấy dữ liệu vị thế COT từ CFTC Socrata API (088691 = Vàng, 133741 = CME Bitcoin)."""
    url = (
        "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
        f"?$where=cftc_contract_market_code='{market_code}'"
        f"&$order=report_date_as_yyyy_mm_dd%20DESC&$limit={limit}"
    )
    return fetch_json(url)


def fetch_treasury_auctions(limit=6):
    """Lấy kết quả đấu thầu trái phiếu/tín phiếu mới nhất từ US Treasury FiscalData."""
    url = (
        "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"
        f"v1/accounting/od/auctions_query?sort=-record_date&page[size]={limit}"
    )
    data = fetch_json(url)
    return data.get("data", [])


def scan_release_schedule(url, pattern):
    """Quét trang thông cáo BEA / Bộ Tài chính Mỹ để phát hiện kỳ công bố mới."""
    html = fetch_text(url)
    matches = re.findall(pattern, html, flags=re.IGNORECASE)
    return list(dict.fromkeys(matches))[:3]


def fetch_fed_rss(limit=5):
    """Quét RSS thông cáo chính sách tiền tệ của Fed để phát hiện sự kiện RMP / FOMC."""
    url = "https://www.federalreserve.gov/feeds/press_monetary.xml"
    raw_xml = fetch_text(url)
    root = ET.fromstring(raw_xml)
    items = []
    for item in root.findall(".//item")[:limit]:
        items.append(
            {
                "title": (item.findtext("title") or "").strip(),
                "pub_date": (item.findtext("pubDate") or "").strip(),
                "link": (item.findtext("link") or "").strip(),
            }
        )
    return items


def to_billions(val):
    return round(val / 1000, 2) if val > 100000 else round(val, 2)


def safe_run(fn, default=None):
    try:
        return fn()
    except Exception as e:
        print(f"[WARN] Bỏ qua lỗi tạm thời ở một nguồn: {e}")
        return default


def main():
    # 1. Tầng 1: Dữ liệu MMF theo quý từ FRED (Triệu USD -> Tỷ USD)
    mmf_total = safe_run(lambda: fetch_fred_series("MMMFFAQ027S", 20), [])
    mmf_tbill = safe_run(lambda: fetch_fred_series("MMMFTBQ027S", 20), [])
    mmf_repo = safe_run(lambda: fetch_fred_series("MMMFRRQ027S", 20), [])
    mmf_retail = safe_run(lambda: fetch_fred_series("HNONMFQ027S", 20), [])

    # 2. Radar Fed Plumbing: Dự trữ NHTM, Kho bạc Fed, TGA, ON RRP
    wresbal_s = safe_run(lambda: fetch_fred_series("WRESBAL", 12), [])
    treast_s = safe_run(lambda: fetch_fred_series("TREAST", 12), [])
    wtregen_s = safe_run(lambda: fetch_fred_series("WTREGEN", 12), [])
    onrrp_s = safe_run(lambda: fetch_fred_series("RPONTSYD", 12), [])
    fed_news = safe_run(lambda: fetch_fed_rss(5), [])

    # 3. Tầng 3: Lãi suất & Rủi ro Tín dụng (FRED)
    sofr_s = safe_run(lambda: fetch_fred_series("SOFR", 10), [])
    iorb_s = safe_run(lambda: fetch_fred_series("IORB", 10), [])
    hy_s = safe_run(lambda: fetch_fred_series("BAMLH0A0HYM2", 15), [])
    vix_s = safe_run(lambda: fetch_fred_series("VIXCLS", 15), [])
    real10y_s = safe_run(lambda: fetch_fred_series("DFII10", 10), [])
    us30y_s = safe_run(lambda: fetch_fred_series("DGS30", 10), [])

    # 4. Tầng 0B: CPI, NFP, Thất nghiệp (BLS Public API v2) & Core PCE (BEA qua FRED PCEPILFE)
    bls_data = safe_run(
        lambda: fetch_bls_v2(["CUUR0000SA0", "CES0000000001", "LNS14000000"]), {}
    )
    pce_s = safe_run(lambda: fetch_fred_series("PCEPILFE", 16), [])
    bea_next = safe_run(
        lambda: scan_release_schedule(
            "https://www.bea.gov/news/schedule",
            r"Personal Income and Outlays[^<]{0,80}",
        ),
        [],
    )

    # 5. Phong vũ biểu Địa chính trị (DXY, Brent, WTI) & Đấu thầu QRA FiscalData
    dxy_s = safe_run(lambda: fetch_fred_series("DTWEXBGS", 10), [])
    brent_s = safe_run(lambda: fetch_fred_series("DCOILBRENTEU", 10), [])
    wti_s = safe_run(lambda: fetch_fred_series("DCOILWTICO", 10), [])
    auctions = safe_run(lambda: fetch_treasury_auctions(6), [])

    # 6. Tầng 4A & 4B: Vàng & Bitcoin (Coinbase, Alternative.me, CFTC COT)
    btc_spot_data = safe_run(
        lambda: fetch_json("https://api.coinbase.com/v2/prices/BTC-USD/spot"), {}
    )
    fng_data = safe_run(
        lambda: fetch_json("https://api.alternative.me/fng/?limit=2"), {}
    )
    gold_cot = safe_run(lambda: fetch_cftc_cot("088691", 156), [])
    btc_cot = safe_run(lambda: fetch_cftc_cot("133741", 156), [])

    # --- TÍNH TOÁN TẦNG 1: MMF ---
    latest_aum = round(mmf_total[-1][1] / 1000, 2) if mmf_total else 8090.0
    prev_aum = round(mmf_total[-2][1] / 1000, 2) if len(mmf_total) > 1 else latest_aum
    qoq_diff = round(latest_aum - prev_aum, 2)

    latest_tbill = round(mmf_tbill[-1][1] / 1000, 2) if mmf_tbill else 3840.0
    latest_repo = round(mmf_repo[-1][1] / 1000, 2) if mmf_repo else 1560.0
    tbill_share = round((latest_tbill / latest_aum) * 100, 2) if latest_aum else 47.5
    repo_share = round((latest_repo / latest_aum) * 100, 2) if latest_aum else 19.3

    retail_curr = round(mmf_retail[-1][1] / 1000, 2) if mmf_retail else 2950.0
    retail_prev = (
        round(mmf_retail[-2][1] / 1000, 2) if len(mmf_retail) > 1 else retail_curr
    )
    retail_diff = round(retail_curr - retail_prev, 2)
    inst_diff = round(qoq_diff - retail_diff, 2)

    # --- TÍNH TOÁN FED PLUMBING ---
    wresbal_b = to_billions(wresbal_s[-1][1]) if wresbal_s else 3220.0
    treast_b = to_billions(treast_s[-1][1]) if treast_s else 4215.0
    treast_4w_b = (
        to_billions(treast_s[-5][1]) if len(treast_s) >= 5 else treast_b
    )
    treast_4w_chg = round(treast_b - treast_4w_b, 2)
    wtregen_b = to_billions(wtregen_s[-1][1]) if wtregen_s else 785.0
    on_rrp_b = to_billions(onrrp_s[-1][1]) if onrrp_s else 185.0

    # --- TÍNH TOÁN TẦNG 3: SOFR, IORB, HY, VIX ---
    sofr_val = sofr_s[-1][1] if sofr_s else 4.15
    iorb_val = iorb_s[-1][1] if iorb_s else 4.15
    hy_curr = round(hy_s[-1][1] * 100) if hy_s else 376
    hy_prev = round(hy_s[-6][1] * 100) if len(hy_s) >= 6 else hy_curr
    vix_curr = vix_s[-1][1] if vix_s else 26.23
    vix_prev = vix_s[-6][1] if len(vix_s) >= 6 else 18.46
    real10y_val = real10y_s[-1][1] if real10y_s else 1.92
    us30y_val = us30y_s[-1][1] if us30y_s else 5.30

    # --- TÍNH TOÁN TẦNG 0B: CPI, CORE PCE, NFP, DXY, BRENT, WTI ---
    cpi_list = bls_data.get("CUUR0000SA0", [])
    cpi_idx = cpi_list[-1][1] if cpi_list else 337.196
    cpi_mom = (
        round(((cpi_list[-1][1] / cpi_list[-2][1]) - 1) * 100, 2)
        if len(cpi_list) >= 2
        else 0.28
    )
    cpi_yoy = (
        round(((cpi_list[-1][1] / cpi_list[-13][1]) - 1) * 100, 2)
        if len(cpi_list) >= 13
        else 2.75
    )

    pce_idx = pce_s[-1][1] if pce_s else 131.312
    pce_mom = (
        round(((pce_s[-1][1] / pce_s[-2][1]) - 1) * 100, 2)
        if len(pce_s) >= 2
        else 0.29
    )
    pce_yoy = (
        round(((pce_s[-1][1] / pce_s[-13][1]) - 1) * 100, 2)
        if len(pce_s) >= 13
        else 2.82
    )

    nfp_list = bls_data.get("CES0000000001", [])
    nfp_total = nfp_list[-1][1] if nfp_list else 159209.0
    nfp_chg = round(nfp_list[-1][1] - nfp_list[-2][1]) if len(nfp_list) >= 2 else 142
    nfp_3m = (
        round((nfp_list[-1][1] - nfp_list[-4][1]) / 3)
        if len(nfp_list) >= 4
        else 158
    )
    unemp_list = bls_data.get("LNS14000000", [])
    unemp_val = unemp_list[-1][1] if unemp_list else 4.0

    dxy_val = round(dxy_s[-1][1], 2) if dxy_s else 106.85
    brent_val = round(brent_s[-1][1], 2) if brent_s else 101.36
    wti_val = round(wti_s[-1][1], 2) if wti_s else 96.80

    # --- TÍNH TOÁN TẦNG 4: COT VÀNG & BITCOIN ---
    gold_net_pct = 2.56
    gold_cot_idx = 68
    if len(gold_cot) >= 2:
        g0, g1 = gold_cot[0], gold_cot[1]
        oi0 = float(g0.get("open_interest_all", 1))
        net0 = float(g0.get("noncomm_positions_long_all", 0)) - float(
            g0.get("noncomm_positions_short_all", 0)
        )
        net1 = float(g1.get("noncomm_positions_long_all", 0)) - float(
            g1.get("noncomm_positions_short_all", 0)
        )
        gold_net_pct = round(((net0 - net1) / max(oi0, 1)) * 100, 2)
        nets = [
            float(x.get("noncomm_positions_long_all", 0))
            - float(x.get("noncomm_positions_short_all", 0))
            for x in gold_cot
        ]
        if max(nets) > min(nets):
            gold_cot_idx = round((net0 - min(nets)) / (max(nets) - min(nets)) * 100)

    btc_spot = float(btc_spot_data.get("data", {}).get("amount", 48050))
    fng_val = int(fng_data["data"][0]["value"]) if fng_data.get("data") else 14
    btc_net = -868
    btc_chg = 73
    btc_cot_idx = 100
    if len(btc_cot) >= 2:
        b0, b1 = btc_cot[0], btc_cot[1]
        btc_net = int(
            float(b0.get("noncomm_positions_long_all", 0))
            - float(b0.get("noncomm_positions_short_all", 0))
        )
        prev_net = int(
            float(b1.get("noncomm_positions_long_all", 0))
            - float(b1.get("noncomm_positions_short_all", 0))
        )
        btc_chg = btc_net - prev_net
        bnets = [
            float(x.get("noncomm_positions_long_all", 0))
            - float(x.get("noncomm_positions_short_all", 0))
            for x in btc_cot
        ]
        if max(bnets) > min(bnets):
            btc_cot_idx = round((btc_net - min(bnets)) / (max(bnets) - min(bnets)) * 100)

    payload = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "source": "GitHub Actions Python ETL v3.0 (FRED + BLS v2 + BEA + Treasury FiscalData + CFTC + Coinbase)",
        "plumbing": {
            "wresbal_b": wresbal_b,
            "treast_b": treast_b,
            "treast_4w_change_b": treast_4w_chg,
            "wtregen_b": wtregen_b,
            "on_rrp_b": on_rrp_b,
        },
        "fed_news": fed_news,
        "macro": {
            "cpi_idx": cpi_idx,
            "cpi_mom": cpi_mom,
            "cpi_yoy": cpi_yoy,
            "pce_idx": pce_idx,
            "pce_mom": pce_mom,
            "pce_yoy": pce_yoy,
            "bea_release_scan": bea_next,
            "nfp_total": nfp_total,
            "nfp_chg": nfp_chg,
            "nfp_3m": nfp_3m,
            "unemp": unemp_val,
            "dxy": dxy_val,
            "brent": brent_val,
            "wti": wti_val,
        },
        "mmf": {
            "total_aum": latest_aum,
            "qoq_flow": qoq_diff,
            "retail_flow": retail_diff,
            "inst_flow": inst_diff,
            "tbill_share": tbill_share,
            "repo_share": repo_share,
            "as_of": mmf_total[-1][0] if mmf_total else "2026-Q3",
        },
        "rates": {
            "sofr": sofr_val,
            "iorb": iorb_val,
            "us30y": us30y_val,
            "real10y": real10y_val,
        },
        "risk": {
            "hy_spread": hy_curr,
            "hy_change_1w": hy_curr - hy_prev,
            "vix_prev": vix_prev,
            "vix_curr": vix_curr,
        },
        "gold": {
            "cot_net_pct": gold_net_pct,
            "cot_index": gold_cot_idx,
        },
        "btc": {
            "spot": round(btc_spot, 2),
            "cot_net_contracts": btc_net,
            "cot_weekly_change": btc_chg,
            "cot_index": btc_cot_idx,
            "fear_greed": fng_val,
        },
        "recent_auctions": [
            {
                "term": a.get("security_term"),
                "type": a.get("security_type"),
                "issue_date": a.get("issue_date"),
                "high_yield": a.get("high_yield"),
                "bid_to_cover": a.get("bid_to_cover_ratio"),
            }
            for a in auctions[:4]
        ],
    }

    with open("macro_data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print("✅ Xuất thành công macro_data.json v3.0 lúc", payload["updated_at"])


if __name__ == "__main__":
    main()