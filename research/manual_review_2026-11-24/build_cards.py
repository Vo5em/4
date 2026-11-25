"""Reproducible manual-review selection from the user-supplied database export."""
import csv
import hashlib
import html
import json
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
SOURCE = Path(r"C:\Users\Egor\Downloads\virtual_trades.csv")
PAIRS = "1000PEPEUSDT ADAUSDT APTUSDT ARBUSDT AVAXUSDT BTCUSDT DOGEUSDT DOTUSDT LINKUSDT LTCUSDT NEARUSDT OPUSDT SOLUSDT SUIUSDT XRPUSDT".split()
MISSING = "не записано в предоставленной выгрузке БД"


def dt(v):
    return datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(timezone.utc)


def time(v):
    return dt(v).isoformat(timespec="microseconds").replace("+00:00", "Z") if v and v != "NULL" else MISSING


def value(r, key):
    return r.get(key) if r.get(key) not in (None, "", "NULL") else MISSING


def main():
    rows = list(csv.DictReader(SOURCE.open(encoding="utf-8-sig", newline="")))
    ids = Counter(r["id"] for r in rows)
    if any(v != 1 for v in ids.values()):
        raise ValueError("Duplicate IDs: resolve before selection")
    closed = [r for r in rows if r["strategy_id"] == "false_breakout" and r["status"] == "closed"]
    selected, summary = [], []
    for symbol in PAIRS:
        group = sorted([r for r in closed if r["symbol"] == symbol], key=lambda r: (dt(r["opened_at"]), int(r["id"])))
        wins = [r for r in group if Decimal(r["profit_usdt"]) > 0]
        losses = [r for r in group if Decimal(r["profit_usdt"]) < 0]
        choices = {}
        def add(r, label):
            choices.setdefault(r["id"], {"row": r, "roles": []})["roles"].append(label)
        if wins:
            add(wins[0], "первая по времени прибыльная")
        if losses:
            add(losses[0], "первая по времени убыточная")
        if group:
            durations = sorted((dt(r["closed_at"]) - dt(r["opened_at"])).total_seconds() for r in group)
            n = len(durations)
            median = (durations[(n-1)//2] + durations[n//2]) / 2
            typical = sorted(group, key=lambda r: (abs((dt(r["closed_at"]) - dt(r["opened_at"])).total_seconds()-median), dt(r["opened_at"]), int(r["id"])))
            unused = [r for r in typical if r["id"] not in choices]
            add((unused or typical)[0], "ближайшая к медианной длительности среди ещё не выбранных")
        summary.append({"symbol": symbol, "closed": len(group), "positive": len(wins), "negative": len(losses), "zero": len(group)-len(wins)-len(losses), "selected_ids": list(choices)})
        for choice in choices.values():
            r = choice["row"]
            wallid = r.get("wall_id", "")
            stamp = wallid.split(":", 3)[3] if wallid.count(":") >= 3 else None
            try:
                first_seen = time(stamp)
            except ValueError:
                first_seen = MISSING
            fields = {
                "ID сделки": r["id"], "Пара": symbol, "Направление": r["side"].upper(),
                "Основание выбора": "; ".join(choice["roles"]),
                "Точное время входа UTC": time(r["opened_at"]),
                "Время обнаружения стены (отдельное поле)": MISSING,
                "first_seen_at из сохранённого wall_id (разбор строки)": first_seen,
                "Время присвоения STABLE": MISSING,
                "Цена стены": value(r, "wall_price"),
                "Объём стены в монетах/контрактах": MISSING,
                "Notional стены USDT (wall_size; единицы по текущему коду)": value(r, "wall_size"),
                "Wall Ratio": value(r, "wall_ratio"),
                "Цена ACTIVE-уровня на момент решения": MISSING,
                "Тип ACTIVE-уровня SUPPORT/RESISTANCE": MISSING,
                "Сторона стены": value(r, "wall_side"),
                "Время Point 1": MISSING, "Цена Point 1 (отдельное поле)": MISSING,
                "Время Point 2": MISSING, "Цена Point 2": MISSING,
                "Время создания PENDING (created_at)": time(r["created_at"]),
                "Плановая цена входа (entry_price)": value(r, "entry_price"),
                "Фактическая виртуальная цена входа (entry_fill_price)": value(r, "entry_fill_price"),
                "Направление триггера": value(r, "entry_trigger_direction"),
                "TP (сохранённая цена)": value(r, "take_profit"),
                "SL (сохранённая цена)": value(r, "stop_loss"),
                "TP bps": value(r, "take_profit_bps"), "SL bps": value(r, "stop_loss_bps"),
                "Время закрытия UTC": time(r["closed_at"]),
                "Причина закрытия": value(r, "close_reason"), "Цена закрытия": value(r, "exit_price"),
                "Net PnL USDT (profit_usdt)": value(r, "profit_usdt"),
                "Gross PnL USDT": value(r, "gross_pnl_usdt"),
                "Комиссия входа USDT": value(r, "entry_fee_usdt"), "Комиссия выхода USDT": value(r, "exit_fee_usdt"),
                "Модель комиссии": value(r, "commission_model"),
                "Версия стратегии": MISSING, "wall_id": value(r, "wall_id"),
                "Окно проверки UTC": f"{first_seen} → {time(r['closed_at'])}",
            }
            selected.append({"id": r["id"], "symbol": symbol, "fields": fields,
                             "chart": "https://www.tradingview.com/chart/?" + urlencode({"symbol": "BYBIT:"+symbol+".P", "interval": "1"}),
                             "source": "Предоставленная пользователем выгрузка PostgreSQL virtual_trades.csv; прямой сверки с сервером нет",
                             "raw_row": r})
    manifest = {"created_at_utc": datetime.now(timezone.utc).isoformat(), "source": str(SOURCE),
                "sha256": hashlib.sha256(SOURCE.read_bytes()).hexdigest(), "rows": len(rows),
                "status_counts": dict(Counter(r['status'] for r in rows)), "closed_false_breakout": len(closed),
                "selected": len(selected), "columns": list(rows[0]),
                "opened_range_utc": [min(r['opened_at'] for r in closed), max(r['opened_at'] for r in closed)],
                "source_hashes": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for folder in ('script','database') for p in (ROOT/folder).glob('*.py')}}
    for name, data in (("cards.json", selected), ("coverage.json", summary), ("manifest.json", manifest)):
        (OUT/name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    intro = """Карточки составлены по предоставленному снимку PostgreSQL virtual_trades.csv.
Прямой сверки с сервером нет. Отсутствие поля в выгрузке не означает его отсутствие в действующей БД.
Свечные реконструкции не выполнялись. Ни одна цена или дата Point 1/Point 2 не восстановлена задним числом.
Ссылка открывает инструмент и минутный интервал; к указанной дате нужно перейти вручную, автоматическое позиционирование не гарантируется.
Выбор не основан на красоте графика: первая прибыльная, первая убыточная и дополнительная ближайшая к медиане длительности.
«Типичная» здесь относится только к длительности, а не к качеству ложного пробоя. При недостатке сделок роли могут совмещаться.
"""
    h = html.escape
    parts = ['<!doctype html><html lang="ru"><meta charset="utf-8"><title>False Breakout — ручная проверка</title><style>body{font:16px/1.5 system-ui;max-width:1100px;margin:35px auto;padding:0 20px;background:#f6f8fa;color:#17202a}article{background:white;padding:25px;margin:25px 0;break-inside:avoid;border:1px solid #d8dee4;border-radius:10px}table{border-collapse:collapse;width:100%}td,th{padding:7px 12px;border-bottom:1px solid #ddd;text-align:left;overflow-wrap:anywhere}td:first-child{width:48%}nav a{display:inline-block;margin:5px}small{color:#555}@media print{article{break-before:page}nav{display:none}}</style><h1>False Breakout: ручная проверка</h1>', '<p>'+h(intro).replace('\n','<br>')+'</p>', '<p>Закрытых сделок: '+str(len(closed))+'; карточек: '+str(len(selected))+'. Все 15 пар представлены.</p><nav>']
    parts += [f'<a href="#{s}">{s}</a>' for s in PAIRS]
    parts += ['</nav><h2>Покрытие</h2><table><tr><th>Пара</th><th>Закрытых</th><th>Net + / − / 0</th><th>ID карточек</th></tr>']
    parts += [f'<tr><td>{x["symbol"]}</td><td>{x["closed"]}</td><td>{x["positive"]} / {x["negative"]} / {x["zero"]}</td><td>{", ".join(x["selected_ids"])}</td></tr>' for x in summary]
    parts += ['</table>']
    for symbol in PAIRS:
        parts.append(f'<h2 id="{symbol}">{symbol}</h2>')
        for card in (c for c in selected if c['symbol'] == symbol):
            parts.append(f'<article id="trade-{card["id"]}"><h3>Сделка #{card["id"]}</h3><p><a href="{h(card["chart"])}">TradingView · Bybit perpetual · 1 минута</a></p><table>')
            parts += [f'<tr><td>{h(k)}</td><td>{h(str(v))}</td></tr>' for k,v in card['fields'].items()]
            parts.append('</table><p><small>Источник чисел и времён: CSV. first_seen_at — разбор wall_id. Единицы wall_size — интерпретация текущего кода. Данных, восстановленных из свечей, нет.</small></p></article>')
    parts.append('</html>')
    (OUT/'cards.html').write_text(''.join(parts), encoding='utf-8')
    print(json.dumps({"rows":len(rows),"closed":len(closed),"cards":len(selected),"coverage":summary},ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
