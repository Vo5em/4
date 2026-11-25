import os
import hashlib
from math import isclose, isfinite
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html import escape
from dataclasses import replace
import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, Filter, StateFilter
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import app.keyboard as kb
from app.runtime import (
    RuntimeController,
    StrategyVersionConflict,
    StrategyWorkerSyncError,
)
from script.engine import StrategyPersistenceError
from script.engine import EngineMode
from script.level_phase import classify_level_trading_status
from script.settings import PairSettings
from script.trade_levels import (
    ENTRY_DISTANCE_BPS,
    effective_strategy_trade_level_bps,
    effective_trade_level_bps,
    estimate_trade_outcomes,
)

admin = Router()
logger = logging.getLogger(__name__)


def _load_admin_user_ids() -> set[int]:
    raw_value = os.getenv("ADMIN_USER_ID", "").strip()
    if not raw_value:
        raise RuntimeError(
            "Set ADMIN_USER_ID to comma-separated Telegram admin user IDs."
        )

    values = [value.strip() for value in raw_value.split(",")]
    if any(not value.isascii() or not value.isdigit() for value in values):
        raise RuntimeError(
            "ADMIN_USER_ID must contain positive integers separated by commas."
        )

    user_ids = {int(value) for value in values}
    if any(user_id <= 0 for user_id in user_ids):
        raise RuntimeError(
            "ADMIN_USER_ID must contain positive integers separated by commas."
        )
    return user_ids


ADMIN_USER_IDS = _load_admin_user_ids()


class SettingsInput(StatesGroup):
    waiting_for_stake = State()
    waiting_for_pair = State()
    waiting_for_new_pair = State()
    waiting_for_strategy = State()
    waiting_for_pair_statistics = State()
    waiting_for_pair_leverage = State()
    waiting_for_trade_level = State()
    waiting_for_open_trade_level = State()


class Admin(Filter):
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user = event.from_user
        chat = event.chat if isinstance(event, Message) else (
            event.message.chat if event.message is not None else None
        )
        return (
            user is not None
            and user.id in ADMIN_USER_IDS
            and chat is not None
            and chat.type == "private"
        )


def _mode_label(mode: str) -> str:
    return {
        EngineMode.RUNNING.value: "Работает",
        EngineMode.ENTRIES_PAUSED.value: "Входы на паузе; открытые сделки сопровождаются",
        EngineMode.STOPPING.value: "Остановка",
        EngineMode.STOPPED.value: "Остановлен",
    }.get(mode, mode)


def _format_ratio(value: float | None, wins: int) -> str:
    if value is not None:
        return f"{value:.2f}"
    return "∞" if wins else "—"


def _feed_label(value: str) -> str:
    return {
        "connecting": "подключение",
        "connected": "подключён",
        "reconnecting": "переподключение",
        "stopped": "остановлен",
    }.get(value, value)


def edit_markup_key(markup) -> tuple:
    if markup is None:
        return ()
    return tuple(
        tuple((button.text, button.callback_data, button.url) for button in row)
        for row in markup.inline_keyboard
    )


async def edit_message_if_changed(message, text: str, reply_markup=None) -> bool:
    """Avoid Telegram's message-is-not-modified error on repeated panel refreshes."""
    current_markup = getattr(message, "reply_markup", None)
    if (
        getattr(message, "text", None) == text
        and edit_markup_key(current_markup) == edit_markup_key(reply_markup)
    ):
        return False
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as error:
        if "message is not modified" in str(error).lower():
            return False
        raise
    return True


async def _refresh_dashboard_after_action(callback, runtime: RuntimeController) -> None:
    """A Telegram edit failure must not change an already committed engine action."""
    if callback.message is None:
        return
    try:
        await edit_message_if_changed(
            callback.message, dashboard_text(runtime), reply_markup=kb.main
        )
    except Exception:
        logger.exception("Could not refresh admin dashboard after state change")


def _date_label(value) -> str:
    if value is None:
        return "нет данных"
    return value.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if value.tzinfo else value.strftime("%Y-%m-%d %H:%M:%S")


def _algorithm_label(value: str) -> str:
    return {
        "working": "работает",
        "waiting": "ожидает данные",
        "stopped": "остановлен",
        "error": "ошибка",
    }.get(value, "нет данных")


def _market_health_label(symbol: str, health: dict) -> str:
    price_age = health.get("price_age_seconds")
    value_age = health.get("price_value_age_seconds")
    book_age = health.get("book_age_seconds")
    synchronized = "да" if health.get("book_synchronized") else "нет"
    if price_age is None or book_age is None:
        return f"{symbol}: возраст данных нет данных / синхр. {synchronized}"
    value_age_label = f"{value_age:.2f} с назад" if value_age is not None else "нет данных"
    return (
        f"{symbol}: цена {price_age:.2f} с; Last Price изменился {value_age_label}; "
        f"стакан {book_age:.2f} с; синхр. {synchronized}"
    )


def _database_label(status: str) -> str:
    return {
        "connected": "последняя операция успешна",
        "unknown": "состояние неизвестно",
        "error": "ошибка",
        "not_configured": "не настроена",
    }.get(status, "нет данных")


def _compact_items(items, max_chars: int) -> str:
    values = [str(item) for item in items]
    if not values:
        return "нет данных"
    if len(", ".join(values)) <= max_chars:
        return ", ".join(values)
    count = 0
    for candidate_count in range(1, len(values) + 1):
        suffix = f" … и ещё {len(values) - candidate_count}"
        candidate = ", ".join(values[:candidate_count])
        if len(candidate) + len(suffix) > max_chars:
            break
        count = candidate_count
    return ", ".join(values[:count]) + f" … и ещё {len(values) - count}"


def pair_statistics_text(runtime: RuntimeController, symbol: str) -> str:
    symbol = symbol.strip().upper()
    settings = runtime.engine.pair_settings.get(symbol)
    if settings is None:
        available = ", ".join(runtime.engine.pair_settings) or "нет настроенных пар"
        return f"Неизвестная пара. Доступные пары: {available}"
    engine = runtime.engine
    status = engine.get_status()
    stats = engine.trade_manager.get_pair_statistics(symbol)
    metric = status["market_analysis"].get(symbol, {})
    strategies = ", ".join(sorted(engine.get_enabled_strategy_ids(symbol))) or "нет"
    feed_error = status["feed_errors"].get(symbol)
    strategy_errors = status["strategy_errors"].get(symbol, {})
    db_error = status.get("database_last_error")
    latest_error = feed_error or db_error or (next(iter(strategy_errors.values()), None))
    error_line = (
        f"Последняя ошибка: {escape(str(latest_error.get('type', 'Error')))}: "
        f"{escape(str(latest_error.get('message', '')))}"
        if latest_error else "Последняя ошибка: нет"
    )
    price = engine.trade_manager.last_prices.get(symbol)
    market_health = status.get("market_data_health", {}).get(symbol, {})
    price_age = market_health.get("price_age_seconds")
    price_value_age = market_health.get("price_value_age_seconds")
    book_age = market_health.get("book_age_seconds")
    potential = metric.get("potential_wall_count")
    stable = metric.get("stable_wall_count")
    win_rate = (
        f"{stats['win_rate_percent']:.1f}%"
        if stats["win_rate_percent"] is not None else "нет данных"
    )
    levels = engine.historical_level_diagnostic_levels.get(
        symbol, engine.historical_levels.get(symbol, ())
    )
    levels_text = "нет данных" if not levels else "; ".join(
        f"{level.get('type')} {float(level.get('price', 0)):g} "
        f"(Pivots Trendln {level.get('pivot_count', level.get('touch_count', '?'))}; "
        f"самостоятельных касаний {level.get('independent_touch_count') if level.get('independent_touch_count') is not None else 'нет данных'}; "
        f"{level.get('timeframe', '?')})"
        for level in levels[:8]
    ) + (f"; ещё {len(levels) - 8}" if len(levels) > 8 else "")
    false_strategy = next((
        strategy for strategy in engine.strategy_registry.get_enabled()
        if strategy.strategy_id == "false_breakout"
    ), None)
    false_diag = (
        false_strategy.diagnostics(symbol, tuple(engine.trade_manager.trades))
        if false_strategy and callable(getattr(false_strategy, "diagnostics", None))
        else {}
    )
    return (
        f"<b>Статистика пары · {symbol}</b>\n\n"
        f"Состояние: {'включена' if settings.enabled else 'выключена'}\n"
        f"Стратегии: {escape(strategies)}\n"
        f"Стена: {settings.min_wall_ratio:g}× от среднего; минимум "
        f"{settings.min_wall_notional_usdt:g} USDT\n"
        f"Дистанция поиска: {settings.max_wall_distance_bps:g} б.п.\n"
        f"Условие входа: подтверждённая устойчивая стена, затем касание цены "
        f"на расстоянии {settings.entry_distance_bps:g} б.п. от стены\n"
        f"Стоп за стеной: {settings.stop_distance_bps:g} б.п.\n"
        f"Время устойчивости: {max(40.0, settings.min_wall_age_seconds):g} с\n"
        f"Подтверждение отскока: {settings.bounce_reversal_bps:g} б.п.; пробоя: "
        f"удержание {settings.breakout_confirm_seconds:g} с за уровнем на "
        f"{settings.breakout_buffer_bps:g} б.п.; разрыв обновлений до "
        f"{settings.breakout_max_update_gap_seconds:g} с\n"
        f"Порог потребления: {settings.consumed_ratio:.0%}\n"
        f"Исторические уровни ({settings.historical_level_timeframe}): {escape(levels_text)}\n"
        f"False Breakout: Point1 {settings.false_breakout_point_1_offset_bps if settings.false_breakout_point_1_offset_bps is not None else 'не задана'} б.п.; "
        f"Point2 {settings.false_breakout_point_2_distance_bps if settings.false_breakout_point_2_distance_bps is not None else 'не задана'} б.п.; "
        f"срок наблюдения {settings.false_breakout_observation_timeout_seconds if settings.false_breakout_observation_timeout_seconds is not None else 'не задан'} с; "
        f"PENDING timeout 15 мин; сценарии наблюдение/Point1/PENDING/OPEN/отменено "
        f"{false_diag.get('observing', 0)}/{false_diag.get('point_1_reached', 0)}/"
        f"{false_diag.get('point_2_reached', 0)}/{false_diag.get('pending', 0)}/"
        f"{false_diag.get('open', 0)}/{false_diag.get('cancelled_scenarios', 0)}\n"
        f"Потенциальные стены: {potential if potential is not None else 'нет данных'}; "
        f"подтверждённые: {stable if stable is not None else 'нет данных'}\n"
        f"Сделки: открыто {stats['open_trades']}, ожидают входа "
        f"{stats['pending_trades']}, закрыто {stats['closed_trades']}\n"
        f"Прибыль: {stats['total_profit_usdt']:+.2f} USDT; за 7 дней "
        f"{stats['weekly_profit_usdt']:+.2f} USDT; плавающая "
        f"{stats['unrealized_profit_usdt'] if stats['unrealized_profit_usdt'] is not None else 'нет данных'}"
        f"{' USDT' if stats['unrealized_profit_usdt'] is not None else ''}\n"
        f"Победы / убытки: {stats['wins']} / {stats['losses']}; "
        f"доля прибыльных: {win_rate}; K/D {_format_ratio(stats['kd_ratio'], stats['wins'])}\n"
        f"Цена: {f'{price:g}' if price is not None else 'нет данных'}; обновлено "
        f"{_date_label(status['last_market_update_at'].get(symbol))}\n"
        f"Свежесть: цена {f'{price_age:.2f} с' if price_age is not None else 'нет данных'}; "
        f"последнее изменение Last Price {f'{price_value_age:.2f} с' if price_value_age is not None else 'нет данных'}; "
        f"стакан {f'{book_age:.2f} с' if book_age is not None else 'нет данных'}; "
        f"синхронизация {'да' if market_health.get('book_synchronized') else 'нет'}\n"
        f"Статус алгоритма: {_algorithm_label(status['algorithm_status'])}; "
        f"поток: {_feed_label(status['feed_status'].get(symbol, 'нет данных'))}\n"
        f"Причина отсутствия входа: {escape(engine.get_entry_block_reason(symbol))}\n"
        f"{error_line}"
    )


def dashboard_text(runtime: RuntimeController) -> str:
    status = runtime.engine.get_status()
    enabled_pairs = status["enabled_pairs"]
    pairs = _compact_items(enabled_pairs, 850) if enabled_pairs else "нет активных пар"
    feed_items = [
        f"{symbol}: {_feed_label(feed)}"
        for symbol, feed in status["feed_status"].items()
    ]
    feeds = _compact_items(feed_items, 480) if feed_items else "нет потоков"
    market_health = status.get("market_data_health", {})
    freshness_items = [
        _market_health_label(symbol, health)
        for symbol, health in list(market_health.items())[:4]
    ]
    freshness = _compact_items(freshness_items, 550)
    strategy_errors = status.get("strategy_errors", {})
    strategy_error_items = [
        f"{symbol} {strategy_id}: {error_type}"
        for symbol, errors in strategy_errors.items()
        for strategy_id, error_type in errors.items()
    ]
    error_text = _compact_items(strategy_error_items, 350) if strategy_error_items else ""
    strategy_error_line = (
        f"\nОшибки стратегий: {escape(error_text)}" if error_text else ""
    )
    feed_errors = status.get("feed_errors", {})
    feed_error_items = [
        f"{symbol}: {escape(str(error['type']))}: {escape(str(error['message']))[:160]} "
        f"({_date_label(error.get('at'))})"
        for symbol, error in feed_errors.items() if error
    ]
    feed_error_text = _compact_items(feed_error_items, 550) if feed_error_items else "нет"
    analysis_active = [
        symbol for symbol, metric in status.get("market_analysis", {}).items()
        if metric.get("updated_at") is not None
    ]
    analysis_status = (
        "анализирует " + _compact_items(analysis_active, 380)
        if analysis_active and status["algorithm_status"] == "working"
        else "ожидает обработку рынка" if status["algorithm_status"] == "waiting"
        else "остановлен" if status["algorithm_status"] == "stopped"
        else "ошибка"
    )
    timestamps = list(status.get("last_market_update_at", {}).values())
    last_update = max(
        timestamps,
        key=lambda value: value.timestamp() if value.tzinfo else value.replace(tzinfo=timezone.utc).timestamp(),
        default=None,
    )
    db_error = status.get("database_last_error")
    db_error_line = (
        f"Ошибка БД: {escape(str(db_error.get('type')))}: "
        f"{escape(str(db_error.get('message')))} ({_date_label(db_error.get('at'))})\n"
        if db_error else "Ошибка БД: нет\n"
    )
    cancelled_count = status.get("cancelled_trade_count")
    cleanup_at = status.get("last_cancelled_cleanup_at")
    cleanup_deleted = status.get("last_cancelled_cleanup_deleted")
    cancelled_line = (
        f"CANCELLED в PostgreSQL: {cancelled_count if cancelled_count is not None else 'нет данных'}\n"
        f"Последняя очистка: {_date_label(cleanup_at)}; удалено {cleanup_deleted if cleanup_deleted is not None else 'нет данных'}\n"
    )
    return (
        "<b>Админ-панель · виртуальная торговля</b>\n\n"
        f"Состояние: {_mode_label(status['mode'])}\n"
        f"Алгоритм: {_algorithm_label(status['algorithm_status'])}\n"
        f"Пары ({len(enabled_pairs)} включено): {pairs}\n"
        f"Рыночные данные: {feeds}\n"
        f"Возраст данных: {freshness}\n"
        f"Поиск и анализ стен: {analysis_status}\n"
        f"Последнее обновление данных: {_date_label(last_update)}\n"
        f"Ошибки потока: {feed_error_text}\n"
        f"PostgreSQL: {_database_label(status['database_status'])}; "
        f"последний успех {_date_label(status['database_last_success_at'])}; "
        f"отложено записей: {status['persistence_pending']}\n"
        f"{cancelled_line}"
        f"Виртуальный баланс: {status['balance_usdt']:.2f} USDT\n"
        f"Плавающий P/L: {status['unrealized_profit_usdt']:+.2f} USDT · "
        f"оценка баланса: {status['equity_usdt']:.2f} USDT\n"
        f"Ставка на сделку: {status['stake_usdt']:.2f} USDT\n"
        "Комиссионная модель новых виртуальных сделок: Maker/Maker; "
        "ставка Maker пары фиксируется отдельно в каждой сделке.\n"
        "Общий лимит сделок не задан; новые входы зависят от сигналов и доступного баланса\n"
        f"Профит всего: {status['total_profit_usdt']:.2f} USDT\n"
        f"Профит за 7 дней: {status['weekly_profit_usdt']:.2f} USDT\n"
        f"Доходность: {status['total_return_percent']:+.2f}% · "
        f"прибыльных сделок: {status['win_rate_percent']:.1f}%\n"
        f"Доступно для новых сделок: {status['available_balance_usdt']:.2f} USDT\n"
        f"Зарезервировано маржи по OPEN: {status['reserved_margin_usdt']:.2f} USDT; "
        "PENDING маржу не резервируют\n"
        f"Победы / убытки: {status['wins']} / {status['losses']} · "
        f"K/D {_format_ratio(status['kd_ratio'], status['wins'])} · "
        f"K/D за 7 дней {_format_ratio(status['weekly_kd_ratio'], status['weekly_wins'])}\n"
        f"Сделки: открыто {status['open_trades']}, ожидают входа {status['pending_trades']}, "
        f"закрыто {status['closed_trades']}\n"
        f"Ожидают сохранения в БД: {status['persistence_pending']}\n"
        f"{db_error_line}{strategy_error_line}"
    )


def pair_settings_text(runtime: RuntimeController) -> str:
    pairs = []
    for symbol, settings in runtime.engine.pair_settings.items():
        state = "включена" if settings.enabled else "выключена"
        strategy_ids = runtime.engine.get_enabled_strategy_ids(symbol)
        strategies = ", ".join(sorted(strategy_ids)) or "нет"
        take_profit_bps, stop_loss_bps = effective_trade_level_bps(
            settings, runtime.engine.trading_settings
        )
        pairs.append(
            f"• {symbol}: {state}; стена {settings.min_wall_ratio:g}× / "
            f"от {settings.min_wall_notional_usdt:g} USDT; "
            f"дистанция поиска {settings.max_wall_distance_bps:g} б.п.; "
            f"вход {settings.entry_distance_bps:g} б.п.; "
            f"стоп за стеной {settings.stop_distance_bps:g} б.п.; "
            f"устойчивость {max(40.0, settings.min_wall_age_seconds):g} с; "
            f"порог потребления {settings.consumed_ratio:.0%}; "
            f"плечо {settings.leverage if settings.leverage is not None else runtime.engine.trading_settings.leverage:g}x; "
            f"комиссии Maker/Taker {settings.maker_fee_rate * 100:.4f}% / {settings.taker_fee_rate * 100:.4f}%; "
            "виртуальная модель Maker/Maker; "
            f"TP {take_profit_bps:g} / SL {stop_loss_bps:g} б.п.; "
            f"стратегии {escape(strategies)}"
        )
    return "\n".join(pairs) or "Торговые пары не настроены."


_PAIR_SETTINGS_PAGE_SIZE = 10
_TRENDLN_DISPLAY_PAGE_SIZE = 5
_PAIR_SETTINGS_SECTIONS = ("main", "levels", "strategies", "false_breakout")
_PAIR_SECTION_LABELS = {
    "main": "Основные", "levels": "Тех. анализ · Trendln",
    "strategies": "Стратегии · TP/SL", "false_breakout": "False Breakout",
}
_PAIR_SECTION_KEYS = {"main": "m", "levels": "l", "strategies": "s", "false_breakout": "f"}
_PAIR_SECTION_BY_KEY = {value: key for key, value in _PAIR_SECTION_KEYS.items()}


def _trendln_role(level_price: float, last_price: float, tick_size: float | None) -> tuple[str, str, float]:
    delta = level_price - last_price
    distance_bps = abs(delta) / last_price * 10000
    tolerance = tick_size if tick_size is not None and tick_size > 0 else 0.0
    if abs(delta) <= tolerance or isclose(abs(delta), tolerance, rel_tol=1e-12, abs_tol=1e-15):
        return "AT_LEVEL", "AT_LEVEL", 0.0
    if delta > 0:
        return "RESISTANCE", "выше цены", distance_bps
    return "SUPPORT", "ниже цены", -distance_bps


def _trendln_phase_status(level: dict) -> str:
    status = level.get("trading_status") or "UNCONFIRMED"
    reason = level.get("trading_status_reason") or level.get("freshness_reason") or "причина не указана"
    analyzer = level.get("freshness_state")
    analyzer_reason = level.get("freshness_reason")
    phase_start = level.get("current_phase_started_at") or "не определено"
    transition = level.get("last_confirmed_transition_at") or "нет"
    analyzer_text = f"; анализ свечей {analyzer}" if analyzer else ""
    reason_text = f"; {analyzer_reason}" if analyzer_reason and analyzer_reason != reason else ""
    return f"{status}{analyzer_text}; граница фазы {phase_start}; переход {transition}; {reason}{reason_text}"


def _trendln_compact_level_reason(level: dict) -> str:
    reason = str(level.get("trading_status_reason") or "")
    if "Начало текущей структуры не подтверждено" in reason:
        return "граница фазы вне окна свечей"
    if "самостоятельного касания" in reason:
        return "нет касания в текущей фазе"
    if "Подтверждённая текущая фаза" in reason:
        phase = level.get("current_phase_side") or "?"
        return f"пробита, фаза {phase}"
    if "TickSize" in reason or "tickSize" in reason:
        return "нет tickSize"
    if "свежей Last Price" in reason:
        return "нет свежей цены"
    if "снимок отсутствует" in reason:
        return "снимок недоступен/устарел"
    if "неподходящей стороне" in reason:
        return "уровень на неверной стороне цены"
    if "в пределах одного tickSize" in reason:
        return "цена у уровня"
    return reason or "причина не указана"


def _format_level_price(price: float) -> str:
    try:
        return format(Decimal(str(price)), "f")
    except (InvalidOperation, TypeError, ValueError):
        return f"{float(price):g}"


def _trendln_level_line(row: dict, *, distance: str, position: str) -> str:
    active_filter = (
        "off" if not row["historical_filter_enabled"] else
        "pass" if row["historical_filter_passes"] else "deny"
    )
    price_label = row.get("formatted_price") or f"{float(row['price']):g}"
    return (
        f"{escape(price_label)} · исторически {escape(str(row['type']))} · "
        f"позиция {position} {distance} · {row['trading_status']} "
        f"({_trendln_compact_level_reason(row)}) · фаза "
        f"{row.get('current_phase_started_at') or row.get('last_confirmed_transition_at') or '?'} · "
        f"касания фазы {row.get('current_phase_touch_count') if row.get('current_phase_touch_count') is not None else '?'} · "
        f"Pivots Trendln {row.get('pivot_count', row['touch_count'])} · "
        f"самостоятельные {row.get('independent_touch_count') if row.get('independent_touch_count') is not None else '?'} · "
        f"последний пробой {row.get('last_confirmed_break_at') or '-'} · фильтр {active_filter}"
    )


def _trendln_snapshot_state(runtime: RuntimeController, symbol: str) -> dict:
    engine = runtime.engine
    settings = engine.pair_settings[symbol]
    updated_at = engine.historical_levels_updated_at.get(symbol)
    error = engine.historical_level_errors.get(symbol)
    applied_settings = engine.historical_level_applied_settings.get(symbol)
    age_seconds = None
    if updated_at is not None:
        normalized = updated_at if updated_at.tzinfo else updated_at.replace(tzinfo=timezone.utc)
        age_seconds = max(0.0, (datetime.now(timezone.utc) - normalized).total_seconds())
    snapshot_refresh_seconds = (
        applied_settings.get("historical_level_refresh_seconds")
        if applied_settings else settings.historical_level_refresh_seconds
    )
    stale = age_seconds is not None and age_seconds > snapshot_refresh_seconds
    market_health = engine.get_market_data_health(symbol)
    price = engine.trade_manager.last_prices.get(symbol)
    price_fresh = bool(market_health.get("price_fresh")) and price is not None and price > 0
    return {
        "updated_at": updated_at,
        "age_seconds": age_seconds,
        "error": error,
        "stale": stale,
        "levels": engine.historical_level_diagnostic_levels.get(
            symbol, engine.historical_levels.get(symbol, ())
        ),
        "candles_analyzed": engine.historical_level_candles_analyzed.get(symbol),
        "applied_settings": applied_settings,
        "current_settings": settings,
        "last_price": price,
        "price_fresh": price_fresh,
        "price_age_seconds": market_health.get("price_age_seconds"),
        "tick_size": engine.instrument_tick_sizes.get(symbol),
    }


def _trendln_actual_settings_text(snapshot: dict) -> str:
    actual = snapshot.get("applied_settings")
    if not actual:
        return "В расчёте: нет успешного снимка"
    labels = (
        ("historical_level_pctbound", "pctbound"),
        ("historical_level_min_touches", "min_touches"),
        ("historical_level_extmethod", "extmethod"),
        ("historical_level_accuracy", "accuracy"),
        ("historical_level_touch_zone_bps", "touch_zone_bps"),
        ("historical_level_touch_reset_bps", "touch_reset_bps"),
        ("historical_level_touch_min_separation_candles", "touch_min_separation_candles"),
        ("historical_level_break_confirm_bps", "break_confirm_bps"),
        ("historical_level_break_confirm_candles", "break_confirm_candles"),
    )
    configured = snapshot["current_settings"]
    fields = []
    for key, label in labels:
        value = actual.get(key, "нет данных")
        if key == "historical_level_pctbound" and isinstance(value, (int, float)):
            rendered = f"{value:g} ({value * 10000:g} bps)"
        else:
            rendered = str(value)
        current = getattr(configured, key)
        suffix = " · сейчас настроено: " + str(current) if current != value else ""
        fields.append(f"{label} {rendered}{suffix}")
    return "В расчёте: " + "; ".join(fields)


def _trendln_level_rows(snapshot: dict) -> tuple[list[dict], list[dict], list[dict]]:
    price = float(snapshot["last_price"]) if snapshot["price_fresh"] else None
    tick_size = snapshot["tick_size"]
    above, below, at_level = [], [], []
    for level in snapshot["levels"]:
        level_price = float(level["price"])
        if price is not None:
            _role, position, signed_bps = _trendln_role(level_price, price, tick_size)
        else:
            position, signed_bps = "NO_DATA", 0.0
        phase = classify_level_trading_status(
            level, price, tick_size,
            price_fresh=snapshot["price_fresh"],
            snapshot_fresh=(not snapshot["stale"] and snapshot["updated_at"] is not None
                            and snapshot["error"] is None),
        )
        filter_enabled = snapshot["current_settings"].historical_level_active_filter_enabled
        expected_position = "BELOW" if str(level.get("type", "")).upper() == "SUPPORT" else "ABOVE"
        filter_passes = phase["trading_status"] == "ACTIVE" and phase["price_position"] == expected_position
        row = {
            **level,
            "formatted_price": _format_level_price(level_price),
            "position": position,
            "signed_distance_bps": signed_bps,
            **phase,
            "historical_filter_enabled": filter_enabled,
            "historical_filter_passes": filter_passes if filter_enabled else None,
            "historical_filter_reason": (
                "допущен: ACTIVE, исторический тип и положение согласованы"
                if filter_passes else phase["trading_status_reason"]
            ) if filter_enabled else "торговый фильтр выключен; действует прежний отбор",
        }
        target = {
            "выше цены": above,
            "ниже цены": below,
            "AT_LEVEL": at_level,
            "NO_DATA": above,
        }[position]
        target.append(row)
    above.sort(key=lambda level: abs(level["signed_distance_bps"]))
    below.sort(key=lambda level: abs(level["signed_distance_bps"]))
    at_level.sort(key=lambda level: abs(level["signed_distance_bps"]))
    return above, below, at_level


def _trendln_level_page_count(above: list, below: list, at_level: list) -> int:
    """Page each price-position group independently, keeping the same page index."""
    return max(1, *(
        (len(group) + _TRENDLN_DISPLAY_PAGE_SIZE - 1) // _TRENDLN_DISPLAY_PAGE_SIZE
        for group in (above, below, at_level)
    ))


def _trendln_wall_matches(runtime: RuntimeController, symbol: str, snapshot: dict) -> list[dict]:
    data, _health = _wall_snapshot(runtime, symbol)
    stable, _candidates = _wall_counts(data)
    levels = snapshot["levels"]
    maximum_bps = runtime.engine.pair_settings[symbol].max_wall_level_distance_bps
    last_price = float(snapshot["last_price"]) if snapshot["price_fresh"] else None
    matches = []
    for wall in stable:
        side = wall.get("side")
        expected_type = "SUPPORT" if side == "buy" else "RESISTANCE"
        wall_price = float(wall.get("price") or 0)
        if wall_price <= 0:
            continue
        for level in levels:
            if str(level.get("type", "")).upper() != expected_type:
                continue
            level_price = float(level.get("price") or 0)
            if level_price <= 0:
                continue
            distance_bps = abs(wall_price - level_price) / level_price * 10000
            current_position = "нет данных"
            if last_price is not None:
                _role, current_position, _signed = _trendln_role(
                    level_price, last_price, snapshot["tick_size"]
                )
            phase = classify_level_trading_status(
                level, last_price, snapshot["tick_size"],
                price_fresh=snapshot["price_fresh"],
                snapshot_fresh=(not snapshot["stale"] and snapshot["updated_at"] is not None
                                and snapshot["error"] is None),
            )
            filter_enabled = runtime.engine.pair_settings[symbol].historical_level_active_filter_enabled
            filter_passes = (
                phase["trading_status"] == "ACTIVE"
                and phase["price_position"] == ("BELOW" if expected_type == "SUPPORT" else "ABOVE")
            )
            matches.append({
                "side": "BID" if side == "buy" else "ASK",
                "wall_price": wall_price,
                "wall_ratio": wall.get("wall_ratio"),
                "level_price": level_price,
                "historical_type": str(level.get("type", "нет данных")).upper(),
                "price_position": phase["price_position"],
                "current_position_label": current_position,
                "touch_count": level.get("touch_count", "нет данных"),
                "independent_touch_count": level.get("independent_touch_count"),
                "current_phase_touch_count": level.get("current_phase_touch_count"),
                "freshness_state": level.get("freshness_state"),
                "structure_state": level.get("structure_state"),
                "freshness_reason": level.get("freshness_reason"),
                **phase,
                "filter_enabled": filter_enabled,
                "filter_passes": filter_passes if filter_enabled else None,
                "current_phase_started_at": level.get("current_phase_started_at"),
                "last_confirmed_transition_at": level.get("last_confirmed_transition_at"),
                "distance_bps": distance_bps,
                "maximum_bps": maximum_bps,
                "distance_passes": distance_bps <= maximum_bps,
                "passes": distance_bps <= maximum_bps and (filter_passes if filter_enabled else True),
                "filter_reason": phase["trading_status_reason"] if filter_enabled else "фильтр выключен",
            })
    matches.sort(key=lambda item: (item["side"], item["wall_price"], item["distance_bps"]))
    return matches


def trendln_levels_text(
    runtime: RuntimeController, symbol: str, section: str = "levels", page: int = 0,
) -> str:
    symbol = symbol.strip().upper()
    if symbol not in runtime.engine.pair_settings:
        return "Пара больше не настроена. Откройте список пар заново."
    if section not in {"levels", "walls"}:
        section = "levels"
    snapshot = _trendln_snapshot_state(runtime, symbol)
    levels = snapshot["levels"]
    status = "ошибка: " + str(snapshot["error"]) if snapshot["error"] else (
        "нет успешного расчёта" if snapshot["updated_at"] is None else
        "УСТАРЕЛ" if snapshot["stale"] else "актуален"
    )
    if snapshot["updated_at"] is not None:
        status += f" · { _date_label(snapshot['updated_at']) }"
        if snapshot["age_seconds"] is not None:
            status += f" · {snapshot['age_seconds']:.0f} с назад"
    price_text = (
        f"{float(snapshot['last_price']):g}"
        if snapshot["price_fresh"] else
        f"нет актуальной цены (последняя известная {snapshot['last_price']:g}, "
        f"возраст {snapshot['price_age_seconds']:.2f} с)"
        if snapshot["last_price"] is not None and snapshot["price_age_seconds"] is not None else
        "нет актуальной цены"
    )
    current = snapshot["current_settings"]
    actual = snapshot.get("applied_settings") or {}
    applied_timeframe = actual.get("historical_level_timeframe", "нет данных")
    applied_requested = actual.get("historical_level_candle_count", "нет данных")
    actual_candles = snapshot.get("candles_analyzed")
    header = (
        f"<b>{escape(symbol)} · Trendln</b> · {escape(section)} · стр. {page + 1}\n"
        f"Last Price: {price_text}\n"
        f"Данные уровней: {escape(status)}\n"
        f"Таймфрейм расчёта: {escape(str(applied_timeframe))} · сейчас {escape(current.historical_level_timeframe)}\n"
        f"Свечи: проанализировано {actual_candles if actual_candles is not None else 'нет данных'} / "
        f"запрошено {applied_requested}; период обновления по снимку "
        f"{actual.get('historical_level_refresh_seconds', 'нет данных')} с; сейчас "
        f"{current.historical_level_refresh_seconds:g} с\n"
        f"{escape(_trendln_actual_settings_text(snapshot))}\n"
        f"Самостоятельные касания — только диагностическая метрика; стратегии используют Pivots Trendln.\n"
        f"Настройки отдельно для новой конфигурации указаны в карточке пары.\n"
    )
    if snapshot["stale"]:
        header += "Сохранённые уровни ниже устарели; показаны как снимок, не как актуальная структура.\n"
    if not snapshot["price_fresh"]:
        header += "Положение уровней относительно Last Price не вычисляется без свежей цены.\n"
    if not levels:
        body = "Нет сохранённых исторических уровней."
    elif section == "levels":
        above, below, at_level = _trendln_level_rows(snapshot)
        if not snapshot["price_fresh"]:
            page_count = _trendln_level_page_count(above, below, at_level)
            page = min(max(0, int(page)), page_count - 1)
            selected = above[page * _TRENDLN_DISPLAY_PAGE_SIZE:(page + 1) * _TRENDLN_DISPLAY_PAGE_SIZE]
            rows_text = "\n".join(
                _trendln_level_line(row, distance="", position="не определена")
                for row in selected
            ) or "Нет сохранённых уровней."
            body = f"Last Price устарела или недоступна; уровни не считаются ACTIVE. · стр. {page + 1}/{page_count}\n{rows_text}"
        else:
            page_count = _trendln_level_page_count(above, below, at_level)
            page = min(max(0, int(page)), page_count - 1)
            first = page * _TRENDLN_DISPLAY_PAGE_SIZE
            last = first + _TRENDLN_DISPLAY_PAGE_SIZE
            upper = above[first:last]
            at_price = at_level[first:last]
            lower = below[first:last]
            tick_label = (
            f"tickSize {snapshot['tick_size']:g}"
            if snapshot["tick_size"] else "tickSize нет данных; AT_LEVEL только при точном совпадении"
        )
            upper_text = "\n".join(
            _trendln_level_line(
                row, distance=f"+{row['signed_distance_bps']:.2f} bps", position=row["position"],
            )
            for row in upper
        ) or "Нет уровней сверху."
            lower_text = "\n".join(
            _trendln_level_line(
                row, distance=f"{row['signed_distance_bps']:.2f} bps", position=row["position"],
            )
            for row in lower
        ) or "Нет уровней снизу."
            at_text = "\n".join(
            _trendln_level_line(row, distance="0 bps", position="AT_LEVEL")
            for row in at_price
        ) or "Нет уровней в пределах tickSize."
            body = (
            f"БЛИЖАЙШИЕ СВЕРХУ · стр. {page + 1}/{page_count}:\n{upper_text}\n\n"
            f"НА УРОВНЕ ЦЕНЫ:\n{at_text}\n\n"
            f"БЛИЖАЙШИЕ СНИЗУ · стр. {page + 1}/{page_count}:\n{lower_text}\n\n"
            f"Допуск AT_LEVEL: {tick_label}"
        )
    else:
        matches = _trendln_wall_matches(runtime, symbol, snapshot)
        page_count = max(1, (len(matches) + _TRENDLN_DISPLAY_PAGE_SIZE - 1) // _TRENDLN_DISPLAY_PAGE_SIZE)
        page = min(max(0, int(page)), page_count - 1)
        selected = matches[page * _TRENDLN_DISPLAY_PAGE_SIZE:(page + 1) * _TRENDLN_DISPLAY_PAGE_SIZE]
        if not selected:
            body = "Нет STABLE-стен с уровнем исторического типа, совместимого со стороной стены."
        else:
            rows = []
            for item in selected:
                ratio = f"{float(item['wall_ratio']):.2f}x" if item["wall_ratio"] is not None else "нет данных"
                passed = "ПРОХОДИТ" if item["passes"] else "НЕ ПРОХОДИТ"
                rows.append(
                    f"{item['side']} стена {item['wall_price']:g} · ratio {ratio}\n"
                    f"уровень {item['level_price']:g} · исторически {item['historical_type']} · "
                    f"позиция {item['price_position']} · статус {item['trading_status']} · "
                    f"фильтр {escape(item['filter_reason'])} · Pivots Trendln {item['touch_count']} · "
                    f"самостоятельные касания {item.get('independent_touch_count') if item.get('independent_touch_count') is not None else 'нет данных'} · "
                    f"касания структуры {item.get('current_phase_touch_count') if item.get('current_phase_touch_count') is not None else 'нет данных'} · "
                    f"последний подтверждённый пробой {item.get('last_confirmed_break_at') or 'нет данных'}\n"
                    f"дистанция стена↔уровень {item['distance_bps']:.2f}/{item['maximum_bps']:g} bps · {passed}"
                )
            body = f"STABLE-сопоставления · стр. {page + 1}/{page_count}\n\n" + "\n\n".join(rows)
    text = header + "\n" + body
    if len(text) > TELEGRAM_TEXT_LIMIT:
        raise AssertionError(f"Trendln page exceeds Telegram limit: {len(text)}")
    return text


def _pair_settings_overview_text(runtime: RuntimeController) -> str:
    pairs = sorted(runtime.engine.pair_settings)
    enabled = sum(runtime.engine.pair_settings[symbol].enabled for symbol in pairs)
    disabled = len(pairs) - enabled
    names = ", ".join(pairs) or "нет"
    max_names_length = 2500
    if len(names) > max_names_length:
        included = []
        current_length = 0
        for symbol in pairs:
            extra = len(symbol) + (2 if included else 0)
            if current_length + extra > max_names_length:
                break
            included.append(symbol)
            current_length += extra
        names = ", ".join(included) + f" … и ещё {len(pairs) - len(included)}"
    trading = runtime.engine.trading_settings
    return (
        "<b>Настройки виртуальной торговли</b>\n\n"
        f"Ставка на сделку: {trading.stake_usdt:.2f} USDT\n"
        f"Начальный баланс: {trading.initial_balance_usdt:.2f} USDT\n"
        f"Глобальные TP / SL: {trading.default_take_profit_bps:g} / "
        f"{trading.default_stop_loss_bps:g} б.п. от Entry\n"
        f"Торговые пары: {len(pairs)} · включено {enabled} · выключено {disabled}\n"
        f"Список: {escape(names)}\n\n"
        "Индивидуальные значения смотрите в карточке выбранной пары."
    )


def pair_settings_list_text(runtime: RuntimeController, page: int) -> str:
    symbols = sorted(runtime.engine.pair_settings)
    pages = max(1, (len(symbols) + _PAIR_SETTINGS_PAGE_SIZE - 1) // _PAIR_SETTINGS_PAGE_SIZE)
    page = max(0, min(int(page), pages - 1))
    return (
        f"<b>Настройки пары</b> · {len(symbols)} пар · стр. {page + 1}/{pages}\n\n"
        "Выберите пару кнопкой или отправьте её символ сообщением."
    )


def pair_settings_list_keyboard(runtime: RuntimeController, page: int = 0) -> InlineKeyboardMarkup:
    symbols = sorted(runtime.engine.pair_settings)
    page_count = max(1, (len(symbols) + _PAIR_SETTINGS_PAGE_SIZE - 1) // _PAIR_SETTINGS_PAGE_SIZE)
    page = max(0, min(int(page), page_count - 1))
    return kb.paginated_pair_keyboard(
        symbols, page,
        lambda symbol: f"settings_pair_select:{symbol}:{page}",
        lambda target: f"settings_pair_page:{target}",
        "settings",
        page_size=_PAIR_SETTINGS_PAGE_SIZE,
        columns=2,
        labels={
            symbol: f"{symbol} · {'вкл' if runtime.engine.pair_settings[symbol].enabled else 'выкл'}"
            for symbol in symbols
        },
    )


def _display_setting(value) -> str:
    if value is None:
        return "Не задано (none)"
    if isinstance(value, bool):
        return "включена" if value else "выключена"
    return str(value)


def _setting_command_value(value) -> str:
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def pair_settings_card_text(runtime: RuntimeController, symbol: str, section: str = "main") -> str:
    symbol = symbol.strip().upper()
    settings = runtime.engine.pair_settings.get(symbol)
    if settings is None:
        return "Пара больше не настроена. Откройте список пар заново."
    if section not in _PAIR_SETTINGS_SECTIONS:
        section = "main"
    strategy_names = _strategy_label(runtime.engine.get_enabled_strategy_ids(symbol))
    fields_by_section = {
        "main": (
            ("enabled", settings.enabled),
            ("min_wall_ratio", settings.min_wall_ratio),
            ("min_wall_notional_usdt", settings.min_wall_notional_usdt),
            ("max_wall_distance_bps", settings.max_wall_distance_bps),
            ("min_wall_age_seconds", settings.min_wall_age_seconds),
            ("consumed_ratio", settings.consumed_ratio),
            ("entry_distance_bps", settings.entry_distance_bps),
            ("stop_distance_bps", settings.stop_distance_bps),
            ("bounce_reversal_bps", settings.bounce_reversal_bps),
            ("breakout_confirm_seconds", settings.breakout_confirm_seconds),
            ("breakout_buffer_bps", settings.breakout_buffer_bps),
            ("breakout_max_update_gap_seconds", settings.breakout_max_update_gap_seconds),
        ),
        "levels": (
            ("historical_level_timeframe", settings.historical_level_timeframe),
            ("historical_level_candle_count", settings.historical_level_candle_count),
            ("historical_level_refresh_seconds", settings.historical_level_refresh_seconds),
            ("historical_level_pctbound", settings.historical_level_pctbound),
            ("historical_level_min_touches", settings.historical_level_min_touches),
            ("historical_level_extmethod", settings.historical_level_extmethod),
            ("historical_level_accuracy", settings.historical_level_accuracy),
            ("historical_level_touch_zone_bps", settings.historical_level_touch_zone_bps),
            ("historical_level_touch_reset_bps", settings.historical_level_touch_reset_bps),
            ("historical_level_touch_min_separation_candles", settings.historical_level_touch_min_separation_candles),
            ("historical_level_break_confirm_bps", settings.historical_level_break_confirm_bps),
            ("historical_level_break_confirm_candles", settings.historical_level_break_confirm_candles),
            ("historical_level_active_filter_enabled", settings.historical_level_active_filter_enabled),
            ("max_wall_level_distance_bps", settings.max_wall_level_distance_bps),
        ),
        "strategies": (
            ("bounce_take_profit_bps", settings.bounce_take_profit_bps),
            ("bounce_stop_loss_bps", settings.bounce_stop_loss_bps),
            ("breakout_take_profit_bps", settings.breakout_take_profit_bps),
            ("breakout_stop_loss_bps", settings.breakout_stop_loss_bps),
            ("take_profit_bps", settings.take_profit_bps),
            ("stop_loss_bps", settings.stop_loss_bps),
            ("false_breakout_take_profit_bps", settings.false_breakout_take_profit_bps),
            ("false_breakout_stop_loss_bps", settings.false_breakout_stop_loss_bps),
        ),
        "false_breakout": (
            ("false_breakout_point_1_offset_bps", settings.false_breakout_point_1_offset_bps),
            ("false_breakout_point_2_distance_bps", settings.false_breakout_point_2_distance_bps),
            ("false_breakout_observation_timeout_seconds", settings.false_breakout_observation_timeout_seconds),
            ("false_breakout_v2_share_bps", settings.false_breakout_v2_share_bps),
            ("false_breakout_v2_reclaim_candles", settings.false_breakout_v2_reclaim_candles),
            ("false_breakout_v3_adaptive_share_bps", settings.false_breakout_v3_adaptive_share_bps),
            ("false_breakout_adaptive_offset_bps", settings.false_breakout_adaptive_offset_bps),
            ("false_breakout_adaptive_min_take_profit_bps", settings.false_breakout_adaptive_min_take_profit_bps),
            ("false_breakout_adaptive_min_net_rr", settings.false_breakout_adaptive_min_net_rr),
        ),
    }
    lines = [
        f"<b>{escape(symbol)} · {_PAIR_SECTION_LABELS[section]}</b>",
        f"Стратегии: {escape(strategy_names)}",
    ]
    if section == "main":
        effective_leverage = settings.leverage or runtime.engine.trading_settings.leverage
        lines.append(f"leverage: {effective_leverage:g}x (изменить: «Плечо по парам»)")
        lines.append(
            f"Комиссии Maker/Taker: {settings.maker_fee_rate * 100:.4f}% / "
            f"{settings.taker_fee_rate * 100:.4f}%"
        )
    if section == "levels":
        snapshot = _trendln_snapshot_state(runtime, symbol)
        lines.append(
            "Уровни по этому снимку: "
            + ("УСТАРЕЛ" if snapshot["stale"] else
               "нет успешного расчёта" if snapshot["updated_at"] is None else "снимок доступен")
        )
        lines.append(_trendln_actual_settings_text(snapshot))
        lines.append(
            "Самостоятельные касания — диагностика; Combined пока использует Pivots Trendln. "
            "reset_bps должен быть больше touch_zone_bps."
        )
        lines.append(
            "Фильтр актуальных уровней: "
            + ("включён для новых сценариев" if settings.historical_level_active_filter_enabled
               else "выключен; используется прежний отбор")
            + ". Введите: <code>SYMBOL historical_level_active_filter_enabled true|false</code>."
        )
        lines.append("Полный список уровней и STABLE-сопоставления: кнопка «Уровни Trendln».")
    if section == "strategies":
        lines.append("Combined использует параметры выбранной политики Bounce или Breakout.")
        for strategy_id in ("bounce", "breakout"):
            tp, sl = effective_strategy_trade_level_bps(
                settings, runtime.engine.trading_settings, strategy_id
            )
            lines.append(f"Эффективно {strategy_id}: TP {tp:g} / SL {sl:g} б.п.")
    if section == "false_breakout":
        lines.append("Фиксированный срок PENDING: 900 секунд (15 минут).")
        lines.append("Это не срок наблюдения до создания PENDING.")
        false_tp = settings.false_breakout_take_profit_bps or settings.take_profit_bps or runtime.engine.trading_settings.default_take_profit_bps
        false_sl = settings.false_breakout_stop_loss_bps or settings.stop_loss_bps or runtime.engine.trading_settings.default_stop_loss_bps
        lines.append(f"Эффективно False Breakout: TP {false_tp:g} / SL {false_sl:g} б.п.")
    for parameter, value in fields_by_section[section]:
        lines.append(f"<code>{parameter}</code>: {_display_setting(value)}")
    lines.extend(("", "Команда изменения: <code>ПАРА параметр значение</code>"))
    for parameter, value in fields_by_section[section]:
        lines.append(
            f"<code>{escape(symbol)} {parameter} {_setting_command_value(value)}</code>"
        )
    if section in {"strategies", "false_breakout"}:
        lines.append("Для сброса необязательного значения используйте <code>none</code>.")
    text = "\n".join(lines)
    if len(text) > TELEGRAM_TEXT_LIMIT:
        raise AssertionError(f"Pair settings card exceeds Telegram limit: {len(text)}")
    return text


def pair_settings_card_keyboard(runtime: RuntimeController, symbol: str, section: str) -> InlineKeyboardMarkup:
    symbol = symbol.strip().upper()
    section = section if section in _PAIR_SETTINGS_SECTIONS else "main"
    sections = [InlineKeyboardButton(
        text=("✓ " if section == target else "") + _PAIR_SECTION_LABELS[target],
        callback_data=f"settings_pair_section:{symbol}:{_PAIR_SECTION_KEYS[target]}",
    ) for target in _PAIR_SETTINGS_SECTIONS]
    rows = [sections[index:index + 2] for index in range(0, len(sections), 2)]
    rows.extend((
        [InlineKeyboardButton(text="К списку пар", callback_data="settings_pair")],
        [InlineKeyboardButton(text="Настройки", callback_data="settings")],
    ))
    if section == "levels":
        rows.append([InlineKeyboardButton(
            text="Уровни Trendln",
            callback_data=f"trendln_view:{symbol}:levels:0",
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def trendln_levels_keyboard(
    runtime: RuntimeController, symbol: str, section: str, page: int,
) -> InlineKeyboardMarkup:
    symbol = symbol.strip().upper()
    snapshot = _trendln_snapshot_state(runtime, symbol)
    if section == "walls":
        total = len(_trendln_wall_matches(runtime, symbol, snapshot))
    else:
        above, below, at_level = _trendln_level_rows(snapshot)
        pages = _trendln_level_page_count(above, below, at_level)
        total = None
    if section == "walls":
        pages = max(1, (total + _TRENDLN_DISPLAY_PAGE_SIZE - 1) // _TRENDLN_DISPLAY_PAGE_SIZE)
    page = max(0, min(int(page), pages - 1))
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=("✓ " if section == "levels" else "") + "Уровни",
                callback_data=f"trendln_view:{symbol}:levels:0",
            ),
            InlineKeyboardButton(
                text=("✓ " if section == "walls" else "") + "STABLE-сопоставления",
                callback_data=f"trendln_view:{symbol}:walls:0",
            ),
        ],
        [
            InlineKeyboardButton(
                text="Назад", callback_data=f"trendln_view:{symbol}:{section}:{max(0, page - 1)}",
            ),
            InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data=f"trendln_view:{symbol}:{section}:{page}"),
            InlineKeyboardButton(
                text="Вперёд", callback_data=f"trendln_view:{symbol}:{section}:{min(pages - 1, page + 1)}",
            ),
        ],
        [InlineKeyboardButton(text="Карточка пары", callback_data=f"settings_pair_section:{symbol}:l")],
        [InlineKeyboardButton(text="Обновить", callback_data=f"trendln_view:{symbol}:{section}:{page}")],
    ])


@admin.callback_query(Admin(), F.data.startswith("trendln_view:"))
async def show_trendln_levels(callback: CallbackQuery, runtime: RuntimeController) -> None:
    try:
        _, symbol, section, raw_page = (callback.data or "").split(":", 3)
        page = int(raw_page)
    except (AttributeError, ValueError):
        await callback.answer("Некорректная страница Trendln", show_alert=True)
        return
    symbol = symbol.strip().upper()
    if symbol not in runtime.engine.pair_settings or section not in {"levels", "walls"} or page < 0:
        await callback.answer("Пара или страница больше недоступны", show_alert=True)
        return
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            trendln_levels_text(runtime, symbol, section, page),
            trendln_levels_keyboard(runtime, symbol, section, page),
        )
    await callback.answer()


def _level_value_label(override: float | None, default: float) -> str:
    if override is None:
        return f"глобальное {default:g} б.п."
    return f"персональное {override:g} б.п."


def trade_level_pair_text(runtime: RuntimeController, symbol: str) -> str:
    symbol = symbol.strip().upper()
    pair = runtime.engine.pair_settings.get(symbol)
    if pair is None:
        return "Пара больше не подключена."
    trading = runtime.engine.trading_settings
    tp_bps, sl_bps = effective_trade_level_bps(pair, trading)
    leverage = pair.leverage or trading.leverage
    notional = trading.stake_usdt * leverage
    entry = 100.0
    tp_long = entry * (1 + tp_bps / 10000)
    sl_long = entry * (1 - sl_bps / 10000)
    tp_short = entry * (1 - tp_bps / 10000)
    sl_short = entry * (1 + sl_bps / 10000)
    long = estimate_trade_outcomes(
        side="long", entry_price=entry, take_profit_price=tp_long,
        stop_loss_price=sl_long, position_notional_usdt=notional,
        taker_fee_rate=pair.maker_fee_rate,
    )
    short = estimate_trade_outcomes(
        side="short", entry_price=entry, take_profit_price=tp_short,
        stop_loss_price=sl_short, position_notional_usdt=notional,
        taker_fee_rate=pair.maker_fee_rate,
    )
    strategies = runtime.engine.get_enabled_strategy_ids(symbol)
    warnings = []
    if "bounce" in strategies and sl_bps <= float(ENTRY_DISTANCE_BPS):
        warnings.append(
            "Bounce: SL может не выйти за стену; такие планы будут отклоняться."
        )
    if "breakout" in strategies and tp_bps <= float(ENTRY_DISTANCE_BPS):
        warnings.append(
            "Breakout: TP может не достичь стены; такие планы будут отклоняться."
        )
    lines = [
        f"<b>{escape(symbol)} · TP / SL</b>",
        f"TP: {_level_value_label(pair.take_profit_bps, trading.default_take_profit_bps)}",
        f"SL: {_level_value_label(pair.stop_loss_bps, trading.default_stop_loss_bps)}",
        f"Эффективно: TP {tp_bps:g} / SL {sl_bps:g} б.п. от Entry",
        f"Оценка: ставка {trading.stake_usdt:g} × {leverage:g}x = {notional:g} USDT; "
        f"Модель виртуальных комиссий: Maker/Maker — {pair.maker_fee_rate * 100:.4f}% на вход и выход. "
        f"Фактические тарифы пары: Maker {pair.maker_fee_rate * 100:.4f}% / "
        f"Taker {pair.taker_fee_rate * 100:.4f}%.",
        "Пример на Entry 100 USDT, до округления по tickSize:",
        f"LONG: TP до комиссий {long['tp_gross_pnl_usdt']:+.4f}, "
        f"TP после комиссий {long['tp_net_pnl_usdt']:+.4f}, "
        f"SL после комиссий {long['sl_net_pnl_usdt']:+.4f} USDT; "
        f"net TP/SL {long['net_reward_risk']:.3f}.",
        f"SHORT: TP до комиссий {short['tp_gross_pnl_usdt']:+.4f}, "
        f"TP после комиссий {short['tp_net_pnl_usdt']:+.4f}, "
        f"SL после комиссий {short['sl_net_pnl_usdt']:+.4f} USDT; "
        f"net TP/SL {short['net_reward_risk']:.3f}.",
        "Это расчётная оценка, не гарантия цены или исполнения.",
    ]
    lines.extend(f"⚠️ {escape(item)}" for item in warnings)
    return "\n".join(lines)


def trade_level_pair_keyboard(runtime: RuntimeController, symbol: str) -> InlineKeyboardMarkup:
    pair = runtime.engine.pair_settings[symbol]
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Изменить TP", callback_data=f"levels_set:pair:{symbol}:tp")],
        [InlineKeyboardButton(text="Изменить SL", callback_data=f"levels_set:pair:{symbol}:sl")],
        [InlineKeyboardButton(text="Сбросить TP к глобальному", callback_data=f"levels_reset:{symbol}:tp")],
        [InlineKeyboardButton(text="Сбросить SL к глобальному", callback_data=f"levels_reset:{symbol}:sl")],
        [InlineKeyboardButton(text="К списку пар", callback_data="levels_pairs")],
        [InlineKeyboardButton(text="Общие TP / SL", callback_data="settings_trade_levels")],
        [InlineKeyboardButton(text="Настройки", callback_data="settings")],
    ])


def trade_levels_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Изменить общий TP", callback_data="levels_set:global:tp")],
        [InlineKeyboardButton(text="Изменить общий SL", callback_data="levels_set:global:sl")],
        [InlineKeyboardButton(text="Настройки пар", callback_data="levels_pairs")],
        [InlineKeyboardButton(text="Назад", callback_data="settings")],
    ])


def trade_levels_text(runtime: RuntimeController) -> str:
    settings = runtime.engine.trading_settings
    lines = [
        "<b>Общие настройки TP / SL</b>",
        f"Глобальный TP от Entry: <b>{settings.default_take_profit_bps:g} б.п.</b>",
        f"Глобальный SL от Entry: <b>{settings.default_stop_loss_bps:g} б.п.</b>",
        "Пара может переопределить TP и SL независимо. Сброс отдельного значения "
        "возвращает его к глобальному.",
    ]
    for symbol, pair in runtime.engine.pair_settings.items():
        tp, sl = effective_trade_level_bps(pair, settings)
        lines.append(f"{escape(symbol)}: эффективно TP {tp:g} / SL {sl:g} б.п.")
    return "\n".join(lines)


def trade_levels_pairs_keyboard(runtime: RuntimeController) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(
        text=f"{symbol} · TP {effective_trade_level_bps(pair, runtime.engine.trading_settings)[0]:g} / "
             f"SL {effective_trade_level_bps(pair, runtime.engine.trading_settings)[1]:g} б.п.",
        callback_data=f"levels_pair:{symbol}",
    )] for symbol, pair in runtime.engine.pair_settings.items()]
    rows.append([InlineKeyboardButton(text="Общие TP / SL", callback_data="settings_trade_levels")])
    rows.append([InlineKeyboardButton(text="Настройки", callback_data="settings")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@admin.message(F.chat.type == "private", Command("id"))
async def dayid(message: Message):
    tg_id = message.from_user.id
    await message.answer(f"{tg_id}")

@admin.message(Admin(), CommandStart())
async def cmd_start(
    message: Message, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    await message.answer(dashboard_text(runtime), reply_markup=kb.main)


@admin.callback_query(Admin(), F.data == "cancel_input")
async def cancel_input(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    await _refresh_dashboard_after_action(callback, runtime)
    await callback.answer("Ввод отменён")


@admin.callback_query(Admin(), F.data == "settings")
async def show_settings(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            _pair_settings_overview_text(runtime) + "\n\n"
            "Настройки сохраняются в PostgreSQL. Пороги, дистанции и плечо "
            "настраиваются отдельно для каждой пары; плечо новых сделок "
            "не меняет уже созданные. Стратегии пары можно "
            "включить или отключить отдельной кнопкой.",
            reply_markup=kb.settings,
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data == "settings_stake")
async def request_stake(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SettingsInput.waiting_for_stake)
    if callback.message is not None:
        await callback.message.answer(
            "Отправьте новую ставку в USDT одним числом, например: <code>25</code>.",
            reply_markup=kb.cancel_input,
        )
    await callback.answer()


@admin.message(Admin(), StateFilter(SettingsInput.waiting_for_stake))
async def update_stake(message: Message, state: FSMContext, runtime: RuntimeController) -> None:
    try:
        stake = float(message.text or "")
        await runtime.update_stake(stake)
    except (ValueError, TypeError):
        await message.answer("Введите положительную сумму в USDT, например <code>25</code>.")
        return
    except Exception:
        await message.answer("Не удалось сохранить ставку в базе данных.")
        return
    await state.clear()
    await message.answer(dashboard_text(runtime), reply_markup=kb.main)


@admin.callback_query(Admin(), F.data == "settings_trade_levels")
async def show_trade_level_settings(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message, trade_levels_text(runtime), trade_levels_keyboard()
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data == "levels_pairs")
async def show_trade_level_pairs(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            "<b>Настройки TP / SL по парам</b>\nВыберите подключённую пару.",
            trade_levels_pairs_keyboard(runtime),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("levels_pair:"))
async def show_trade_level_pair(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    symbol = callback.data.split(":", 1)[1].strip().upper()
    pair = runtime.engine.pair_settings.get(symbol)
    if pair is None:
        await callback.answer("Пара больше не подключена", show_alert=True)
        return
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            trade_level_pair_text(runtime, symbol),
            trade_level_pair_keyboard(runtime, symbol),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("levels_set:"))
async def request_trade_level_value(
    callback: CallbackQuery, state: FSMContext, runtime: RuntimeController
) -> None:
    parts = callback.data.split(":")
    if len(parts) not in {3, 4} or parts[1] not in {"global", "pair"}:
        await callback.answer("Некорректная настройка", show_alert=True)
        return
    scope = parts[1]
    if scope == "global":
        if len(parts) != 3:
            await callback.answer("Некорректная настройка", show_alert=True)
            return
        field = parts[2]
        symbol = None
    else:
        if len(parts) != 4:
            await callback.answer("Некорректная настройка", show_alert=True)
            return
        symbol, field = parts[2].strip().upper(), parts[3]
        if symbol not in runtime.engine.pair_settings:
            await callback.answer("Пара больше не подключена", show_alert=True)
            return
    if field not in {"tp", "sl"}:
        await callback.answer("Неизвестный параметр", show_alert=True)
        return
    await state.update_data(level_scope=scope, level_symbol=symbol, level_field=field)
    await state.set_state(SettingsInput.waiting_for_trade_level)
    prompt = (
        "Введите положительное значение в bps, например <code>5</code>."
        if scope == "global" else
        f"Введите персональное значение {field.upper()} для <code>{escape(symbol)}</code> в bps."
    )
    if callback.message is not None:
        await callback.message.answer(
            prompt + "\nДля возврата к глобальному значению используйте отдельную кнопку сброса.",
            reply_markup=kb.cancel_input,
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("levels_reset:"))
async def reset_pair_trade_level(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3 or parts[2] not in {"tp", "sl"}:
        await callback.answer("Некорректная настройка", show_alert=True)
        return
    symbol, field = parts[1].strip().upper(), parts[2]
    current = runtime.engine.pair_settings.get(symbol)
    if current is None:
        await callback.answer("Пара больше не подключена", show_alert=True)
        return
    attribute = "take_profit_bps" if field == "tp" else "stop_loss_bps"
    try:
        await runtime.update_pair_settings(replace(current, **{attribute: None}))
    except Exception:
        logger.exception("Could not reset %s bps override for %s", field, symbol)
        await callback.answer("Не удалось сохранить настройку; состояние не изменено", show_alert=True)
        return
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            trade_level_pair_text(runtime, symbol),
            trade_level_pair_keyboard(runtime, symbol),
        )
    await callback.answer(f"{field.upper()} снова использует глобальное значение")


@admin.message(Admin(), StateFilter(SettingsInput.waiting_for_trade_level))
async def update_trade_level_value(
    message: Message, state: FSMContext, runtime: RuntimeController
) -> None:
    data = await state.get_data()
    try:
        value = float(message.text or "")
        if not isfinite(value) or value <= 0:
            raise ValueError("Значение должно быть положительным конечным числом")
        scope, symbol, field = (
            data.get("level_scope"), data.get("level_symbol"), data.get("level_field")
        )
        if field not in {"tp", "sl"} or scope not in {"global", "pair"}:
            raise ValueError("Сессия настройки устарела; откройте меню заново")
        if scope == "global":
            await runtime.update_trade_level_defaults(
                take_profit_bps=value if field == "tp" else None,
                stop_loss_bps=value if field == "sl" else None,
            )
            text = trade_levels_text(runtime)
            markup = trade_levels_keyboard()
        else:
            current = runtime.engine.pair_settings.get(str(symbol).upper())
            if current is None:
                raise ValueError("Пара больше не подключена")
            attribute = "take_profit_bps" if field == "tp" else "stop_loss_bps"
            await runtime.update_pair_settings(replace(current, **{attribute: value}))
            text = trade_level_pair_text(runtime, str(symbol))
            markup = trade_level_pair_keyboard(runtime, str(symbol).upper())
    except (ValueError, TypeError) as error:
        await message.answer(f"Настройка отклонена: {escape(str(error))}")
        return
    except Exception:
        logger.exception("Could not save TP/SL settings")
        await message.answer("Не удалось сохранить TP/SL и связанные планы; прежние настройки сохранены.")
        return
    await state.clear()
    await message.answer(text, reply_markup=markup)


@admin.callback_query(Admin(), F.data == "settings_pair")
async def request_pair_settings(
    callback: CallbackQuery, state: FSMContext, runtime: RuntimeController
) -> None:
    previous = await state.get_data()
    page = int(previous.get("pair_list_page", 0) or 0)
    await state.set_state(SettingsInput.waiting_for_pair)
    await state.update_data(pair_section="main", pair_list_page=page)
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            pair_settings_list_text(runtime, page),
            reply_markup=pair_settings_list_keyboard(runtime, page),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("settings_pair_page:"))
async def navigate_pair_settings_list(
    callback: CallbackQuery, state: FSMContext, runtime: RuntimeController
) -> None:
    try:
        page = int((callback.data or "").rsplit(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Некорректная страница", show_alert=True)
        return
    await state.set_state(SettingsInput.waiting_for_pair)
    await state.update_data(pair_list_page=page, pair_section="main")
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message, pair_settings_list_text(runtime, page),
            pair_settings_list_keyboard(runtime, page),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("settings_pair_select:"))
async def select_settings_pair(
    callback: CallbackQuery, state: FSMContext, runtime: RuntimeController
) -> None:
    try:
        _, symbol, raw_page = (callback.data or "").split(":", 2)
        page = int(raw_page)
    except (ValueError, AttributeError):
        await callback.answer("Некорректный выбор пары", show_alert=True)
        return
    symbol = symbol.strip().upper()
    if symbol not in runtime.engine.pair_settings:
        await callback.answer("Пара больше не настроена. Список обновлён.", show_alert=True)
        if callback.message is not None:
            await edit_message_if_changed(
                callback.message, pair_settings_list_text(runtime, page),
                pair_settings_list_keyboard(runtime, page),
            )
        return
    await state.set_state(SettingsInput.waiting_for_pair)
    await state.update_data(pair_symbol=symbol, pair_section="main", pair_list_page=page)
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message, pair_settings_card_text(runtime, symbol, "main"),
            pair_settings_card_keyboard(runtime, symbol, "main"),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("settings_pair_section:"))
async def navigate_pair_settings_section(
    callback: CallbackQuery, state: FSMContext, runtime: RuntimeController
) -> None:
    try:
        _, symbol, raw_section = (callback.data or "").split(":", 2)
    except ValueError:
        await callback.answer("Некорректный раздел", show_alert=True)
        return
    symbol = symbol.upper()
    section = _PAIR_SECTION_BY_KEY.get(raw_section, raw_section)
    if symbol not in runtime.engine.pair_settings or section not in _PAIR_SETTINGS_SECTIONS:
        await callback.answer("Пара или раздел больше недоступны", show_alert=True)
        return
    await state.set_state(SettingsInput.waiting_for_pair)
    await state.update_data(pair_symbol=symbol, pair_section=section)
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message, pair_settings_card_text(runtime, symbol, section),
            pair_settings_card_keyboard(runtime, symbol, section),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data == "settings_add_pair")
async def request_add_pair(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SettingsInput.waiting_for_new_pair)
    if callback.message is not None:
        await callback.message.answer(
            "Отправьте символ линейного USDT-контракта Bybit, например "
            "<code>ETHUSDT</code>. Пара добавится с настройками по умолчанию; "
            "параметры можно будет изменить в разделе «Настроить пару».",
            reply_markup=kb.cancel_input,
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data == "settings_strategy")
async def request_strategy_settings(
    callback: CallbackQuery, state: FSMContext, runtime: RuntimeController
) -> None:
    await state.clear()
    rows = []
    statuses = []
    for symbol in runtime.engine.pair_settings:
        selected = runtime.engine.get_enabled_strategy_ids(symbol)
        mode = _strategy_label(selected)
        feed = _feed_label(runtime.engine.feed_status.get(symbol, "нет данных"))
        statuses.append(f"{symbol}: {mode} · данные: {feed}")
        version = runtime.engine.strategy_versions.get(symbol, 0)
        rows.append([InlineKeyboardButton(
            text=f"{symbol} · {mode}", callback_data=f"stratpair:{symbol}:{version}"
        )])
    rows.append([InlineKeyboardButton(text="На главную", callback_data="dashboard")])
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            "<b>Стратегии по парам</b>\n\n" + ("\n".join(statuses) or "Пары не настроены."),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
    await callback.answer()


def _strategy_label(strategy_ids: set[str]) -> str:
    if not strategy_ids:
        return "Отключено"
    names = {
        "bounce": "Отскок", "breakout": "Пробой",
        "false_breakout": "Ложный пробой", "combined": "Комбинированная",
        "stable_wall_v1": "Устаревший режим",
    }
    return ", ".join(names.get(item, item) for item in sorted(strategy_ids))


def _strategy_selection_buttons(symbol: str, selected: set[str], version: int):
    strategies = (
        ("bounce", "Bounce · Отскок"),
        ("breakout", "Breakout · Пробой"),
        ("false_breakout", "False Breakout · Ложный пробой"),
        ("combined", "Combined · Комбинированная"),
    )
    rows = [[InlineKeyboardButton(
        text=("✓ " if strategy_id in selected else "") + label,
        callback_data=f"stratset:{symbol}:{strategy_id}:{version}",
    )] for strategy_id, label in strategies]
    rows.append([InlineKeyboardButton(
        text="Отключить все", callback_data=f"stratset:{symbol}:off:{version}"
    )])
    return rows


@admin.callback_query(Admin(), F.data.startswith("stratpair:"))
async def choose_strategy_pair(callback: CallbackQuery, runtime: RuntimeController) -> None:
    _, raw_symbol, _ = (callback.data or "").split(":", 2)
    symbol = raw_symbol.upper()
    if symbol not in runtime.engine.pair_settings:
        await callback.answer("Пара больше не настроена", show_alert=True)
        return
    current = runtime.engine.get_enabled_strategy_ids(symbol)
    buttons = _strategy_selection_buttons(
        symbol, current, runtime.engine.strategy_versions.get(symbol, 0)
    )
    buttons.append([InlineKeyboardButton(text="К списку пар", callback_data="settings_strategy")])
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            f"<b>{escape(symbol)}</b> · активны: {_strategy_label(current)}\n"
            "Нажмите стратегию, чтобы включить или выключить её:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("stratset:"))
async def set_pair_strategy(callback: CallbackQuery, runtime: RuntimeController) -> None:
    parts = (callback.data or "").split(":", 3)
    if len(parts) != 4:
        await callback.answer("Некорректная команда. Обновите список пар.", show_alert=True)
        return
    _, raw_symbol, strategy_id, raw_version = parts
    symbol = raw_symbol.upper()
    try:
        expected_version = int(raw_version)
    except ValueError:
        await callback.answer("Некорректная версия настройки", show_alert=True)
        return
    strategy_ids = set(runtime.engine.strategy_registry.strategy_ids)
    if symbol not in runtime.engine.pair_settings or strategy_id not in strategy_ids | {"off"}:
        await callback.answer("Некорректная пара или стратегия", show_alert=True)
        return
    selected = (
        set() if strategy_id == "off"
        else runtime.engine.get_enabled_strategy_ids(symbol) ^ {strategy_id}
    )
    worker_error = False
    try:
        await runtime.update_enabled_strategies(
            symbol, selected, callback.from_user.id, expected_version
        )
    except StrategyVersionConflict:
        await callback.answer(
            "Настройка пары уже изменилась. Откройте список пар заново.",
            show_alert=True,
        )
        return
    except StrategyPersistenceError:
        await callback.answer(
            "Не удалось сохранить режим в PostgreSQL. Настройка не применена; техническая причина записана в журнал.",
            show_alert=True,
        )
        return
    except StrategyWorkerSyncError:
        # The database commit and in-memory selection already succeeded.
        worker_error = True
    except Exception:
        logger.exception("Unexpected strategy switch failure for %s", symbol)
        await callback.answer(
            "Не удалось применить режим. Техническая причина записана в журнал.",
            show_alert=True,
        )
        return
    current_selection = runtime.engine.get_enabled_strategy_ids(symbol)
    mode_text = _strategy_label(current_selection)
    feed_text = _feed_label(runtime.engine.feed_status.get(symbol, "нет данных"))
    confirmation = (
        f"Режим {mode_text} для {symbol} сохранён."
        if not worker_error
        else f"Режим {mode_text} для {symbol} сохранён, но поток данных требует проверки ({feed_text})."
    )
    try:
        await callback.answer(confirmation, show_alert=worker_error)
    except Exception:
        logger.exception("Telegram could not acknowledge saved strategy for %s", symbol)
    rows = _strategy_selection_buttons(
        symbol, current_selection, runtime.engine.strategy_versions.get(symbol, 0)
    )
    rows.append([InlineKeyboardButton(text="К списку пар", callback_data="settings_strategy")])
    if callback.message is not None:
        text = (
            f"<b>{escape(symbol)}</b> · режим сохранён: {escape(mode_text)}\n"
            f"Данные: {escape(feed_text)}\n"
            "Ожидающие входы отключённых стратегий отменены; открытые виртуальные сделки продолжают сопровождаться."
        )
        markup = InlineKeyboardMarkup(inline_keyboard=rows)
        try:
            await edit_message_if_changed(callback.message, text, reply_markup=markup)
        except Exception as error:
            logger.error(
                "Strategy for %s was saved, but Telegram message refresh failed (%s)",
                symbol, type(error).__name__,
            )
            try:
                await callback.message.answer(
                    f"Режим {_strategy_label(current_selection)} для {escape(symbol)} сохранён в PostgreSQL. "
                    "Сообщение панели не обновилось; откройте раздел «Стратегии по парам» заново.",
                    reply_markup=markup,
                )
            except Exception as error:
                logger.error(
                    "Could not send fallback confirmation for saved strategy %s (%s)",
                    symbol, type(error).__name__,
                )


@admin.message(Admin(), StateFilter(SettingsInput.waiting_for_strategy))
async def update_pair_strategy(
    message: Message, state: FSMContext, runtime: RuntimeController
) -> None:
    parts = (message.text or "").split()
    if len(parts) != 3 or parts[2].lower() not in {"on", "off"}:
        await message.answer("Формат: <code>ПАРА strategy_id on|off</code>.")
        return
    symbol, strategy_id, action = parts[0].upper(), parts[1], parts[2].lower()
    if symbol not in runtime.engine.pair_settings:
        await message.answer("Сначала добавьте эту пару в настройках.")
        return
    if strategy_id not in runtime.engine.strategy_registry.strategy_ids:
        await message.answer("Неизвестный strategy_id. Проверьте список в подсказке.")
        return
    selected = {strategy_id} if action == "on" else set()
    try:
        await runtime.update_enabled_strategies(symbol, selected, message.from_user.id if message.from_user else None)
    except KeyError:
        await message.answer("Неизвестный strategy_id. Проверьте список в подсказке.")
        return
    except Exception:
        await message.answer("Не удалось сохранить стратегии пары в базе данных.")
        return
    await state.clear()
    await message.answer(
        f"Стратегии для {symbol} сохранены: "
        f"{escape(', '.join(sorted(selected)) or 'нет')}\n\n"
        + dashboard_text(runtime),
        reply_markup=kb.main,
    )


@admin.message(Admin(), StateFilter(SettingsInput.waiting_for_new_pair))
async def add_pair(
    message: Message,
    state: FSMContext,
    runtime: RuntimeController,
) -> None:
    try:
        settings = await runtime.add_pair(message.text or "")
    except ValueError as error:
        await message.answer(f"Не удалось добавить пару: {error}")
        return
    except Exception:
        await message.answer("Не удалось сохранить новую пару в базе данных.")
        return
    await state.clear()
    await message.answer(
        f"Пара {settings.symbol} добавлена.\n\n" + dashboard_text(runtime),
        reply_markup=kb.main,
    )


@admin.message(Admin(), StateFilter(SettingsInput.waiting_for_pair))
async def update_pair_settings(
    message: Message,
    state: FSMContext,
    runtime: RuntimeController,
) -> None:
    parts = (message.text or "").split()
    if len(parts) == 1:
        symbol = parts[0].strip().upper()
        if symbol not in runtime.engine.pair_settings:
            await message.answer(
                "Пара не найдена. Выберите её кнопкой или проверьте символ.\n"
                + pair_settings_list_text(runtime, 0),
                reply_markup=pair_settings_list_keyboard(runtime, 0),
            )
            return
        data = await state.get_data()
        await state.update_data(pair_symbol=symbol, pair_section="main")
        await message.answer(
            pair_settings_card_text(runtime, symbol, "main"),
            reply_markup=pair_settings_card_keyboard(runtime, symbol, "main"),
        )
        return
    if len(parts) != 3:
        await message.answer("Неверный формат. Пример: <code>BTCUSDT entry_distance_bps 1.5</code>.")
        return
    symbol, parameter, raw_value = parts[0].upper(), parts[1], parts[2]
    current = runtime.engine.pair_settings.get(symbol)
    if current is None:
        await message.answer(
            "Эта пара не добавлена. Сначала добавьте её кнопкой "
            "«Добавить USDT-пару» в настройках."
        )
        return

    numeric_fields = {
        "min_wall_ratio", "min_wall_notional_usdt", "max_wall_distance_bps", "min_wall_age_seconds",
        "consumed_ratio", "entry_distance_bps", "stop_distance_bps", "bounce_reversal_bps",
        "breakout_confirm_seconds", "breakout_buffer_bps", "breakout_max_update_gap_seconds",
        "historical_level_candle_count", "historical_level_refresh_seconds",
        "historical_level_pctbound", "historical_level_min_touches",
        "historical_level_accuracy",
        "historical_level_touch_zone_bps", "historical_level_touch_reset_bps",
        "historical_level_touch_min_separation_candles",
        "historical_level_break_confirm_bps", "historical_level_break_confirm_candles",
        "max_wall_level_distance_bps", "bounce_take_profit_bps", "bounce_stop_loss_bps",
        "breakout_take_profit_bps", "breakout_stop_loss_bps",
        "false_breakout_point_1_offset_bps", "false_breakout_point_2_distance_bps",
        "false_breakout_observation_timeout_seconds", "false_breakout_take_profit_bps",
        "false_breakout_stop_loss_bps",
        "false_breakout_v2_share_bps", "false_breakout_v2_reclaim_candles",
        "false_breakout_v3_adaptive_share_bps", "false_breakout_adaptive_offset_bps",
        "false_breakout_adaptive_min_take_profit_bps", "false_breakout_adaptive_min_net_rr",
    }
    nullable_fields = {
        "bounce_take_profit_bps", "bounce_stop_loss_bps",
        "breakout_take_profit_bps", "breakout_stop_loss_bps",
        "false_breakout_point_1_offset_bps", "false_breakout_point_2_distance_bps",
        "false_breakout_observation_timeout_seconds", "false_breakout_take_profit_bps",
        "false_breakout_stop_loss_bps",
    }
    if parameter == "enabled":
        if raw_value.lower() not in {"true", "false", "1", "0", "on", "off"}:
            await message.answer("Для enabled используйте true/false.")
            return
        value = raw_value.lower() in {"true", "1", "on"}
    elif parameter == "historical_level_active_filter_enabled":
        if raw_value.lower() not in {"true", "false", "1", "0", "on", "off"}:
            await message.answer("Для historical_level_active_filter_enabled используйте true/false.")
            return
        value = raw_value.lower() in {"true", "1", "on"}
    elif parameter == "historical_level_timeframe":
        value = raw_value
    elif parameter == "historical_level_extmethod":
        value = raw_value.upper()
    elif parameter in numeric_fields and parameter in nullable_fields and raw_value.lower() == "none":
        value = None
    elif parameter in numeric_fields:
        try:
            value = (
                int(raw_value) if parameter in {
                    "historical_level_candle_count", "historical_level_min_touches",
                    "historical_level_accuracy", "historical_level_touch_min_separation_candles",
                    "historical_level_break_confirm_candles",
                    "false_breakout_v2_share_bps", "false_breakout_v2_reclaim_candles",
                    "false_breakout_v3_adaptive_share_bps",
                }
                else float(raw_value)
            )
        except ValueError:
            await message.answer("Для этого параметра нужно числовое значение.")
            return
        if parameter == "min_wall_age_seconds" and value < 40:
            await message.answer("Минимальная устойчивость стены для стратегий — 40 секунд.")
            return
    else:
        await message.answer("Неизвестный параметр. Используйте список из подсказки.")
        return

    try:
        updated = replace(current, **{parameter: value})
        await runtime.update_pair_settings(updated)
    except ValueError as error:
        await message.answer(f"Настройка отклонена: {error}")
        return
    except Exception:
        await message.answer("Не удалось сохранить настройки пары в базе данных.")
        return
    data = await state.get_data()
    parameter_sections = {
        "historical_level_timeframe": "levels",
        "historical_level_candle_count": "levels",
        "historical_level_refresh_seconds": "levels",
        "historical_level_pctbound": "levels",
        "historical_level_min_touches": "levels",
        "historical_level_extmethod": "levels",
        "historical_level_accuracy": "levels",
        "historical_level_touch_zone_bps": "levels",
        "historical_level_touch_reset_bps": "levels",
        "historical_level_touch_min_separation_candles": "levels",
        "historical_level_break_confirm_bps": "levels",
        "historical_level_break_confirm_candles": "levels",
        "historical_level_active_filter_enabled": "levels",
        "max_wall_level_distance_bps": "levels",
        "bounce_take_profit_bps": "strategies", "bounce_stop_loss_bps": "strategies",
        "breakout_take_profit_bps": "strategies", "breakout_stop_loss_bps": "strategies",
        "false_breakout_take_profit_bps": "strategies", "false_breakout_stop_loss_bps": "strategies",
        "false_breakout_point_1_offset_bps": "false_breakout",
        "false_breakout_point_2_distance_bps": "false_breakout",
        "false_breakout_observation_timeout_seconds": "false_breakout",
        "false_breakout_v2_share_bps": "false_breakout",
        "false_breakout_v2_reclaim_candles": "false_breakout",
        "false_breakout_v3_adaptive_share_bps": "false_breakout",
        "false_breakout_adaptive_offset_bps": "false_breakout",
        "false_breakout_adaptive_min_take_profit_bps": "false_breakout",
        "false_breakout_adaptive_min_net_rr": "false_breakout",
    }
    section = parameter_sections.get(parameter, data.get("pair_section", "main"))
    if section not in _PAIR_SETTINGS_SECTIONS:
        section = "main"
    await state.set_state(SettingsInput.waiting_for_pair)
    await state.update_data(pair_symbol=symbol, pair_section=section)
    await message.answer(
        f"Настройка {escape(parameter)} сохранена для {escape(symbol)}.\n\n"
        + pair_settings_card_text(runtime, symbol, section),
        reply_markup=pair_settings_card_keyboard(runtime, symbol, section),
    )


@admin.callback_query(Admin(), F.data == "moreinfo")
async def show_statistics(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    stats = runtime.engine.get_status()
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            "<b>Статистика виртуальных сделок</b>\n\n"
            f"Закрыто сделок: {stats['closed_trades']}\n"
            f"Прибыль: {stats['total_profit_usdt']:.2f} USDT\n"
            f"Профит за 7 дней: {stats['weekly_profit_usdt']:.2f} USDT\n"
            f"Побед / убытков: {stats['wins']} / {stats['losses']}\n"
            f"K/D всего: {_format_ratio(stats['kd_ratio'], stats['wins'])}\n"
            f"K/D за 7 дней: {_format_ratio(stats['weekly_kd_ratio'], stats['weekly_wins'])}\n"
            f"Доходность к начальному балансу: {stats['total_return_percent']:.2f}%\n"
            f"Доля прибыльных: {stats['win_rate_percent']:.1f}%\n"
            f"Плавающий P/L: {stats['unrealized_profit_usdt']:+.2f} USDT\n"
            f"Доступно для новых сделок: {stats['available_balance_usdt']:.2f} USDT\n"
            f"Открыто / ожидают входа: {stats['open_trades']} / {stats['pending_trades']}\n"
            f"Баланс: {stats['balance_usdt']:.2f} USDT",
            reply_markup=kb.back,
        )
    await callback.answer()


_DEALS_PAGE_SIZE = 5


def _deal_token(trade: dict) -> str:
    return hashlib.sha256(str(trade.get("signal_id", "")).encode()).hexdigest()[:20]


def _trade_for_token(runtime: RuntimeController, token: str) -> dict | None:
    matches = [
        trade for trade in runtime.engine.trade_manager.trades
        if _deal_token(trade) == token
    ]
    return matches[0] if len(matches) == 1 else None


def _strategy_name(strategy_id: str) -> str:
    return {
        "bounce": "Bounce", "breakout": "Breakout",
        "false_breakout": "False Breakout", "combined": "Combined",
    }.get(
        strategy_id, strategy_id or "нет данных"
    )


def _wall_side_label(wall_side: str) -> str:
    return {"buy": "BID", "sell": "ASK"}.get(str(wall_side).lower(), str(wall_side).upper())


def _deal_list_text(runtime: RuntimeController, section: str, page: int) -> tuple[str, InlineKeyboardMarkup]:
    manager = runtime.engine.trade_manager
    trades = manager.get_open_trades() if section == "open" else manager.get_pending_trades()
    trades = sorted(trades, key=lambda item: (str(item.get("created_at") or ""), item.get("signal_id", "")))
    page_count = max(1, (len(trades) + _DEALS_PAGE_SIZE - 1) // _DEALS_PAGE_SIZE)
    page = max(0, min(page, page_count - 1))
    title = "Открытые · OPEN" if section == "open" else "Запланированные · PENDING"
    lines = [f"<b>Менеджер сделок · {title}</b> · стр. {page + 1}/{page_count}", f"Всего: {len(trades)}"]
    start = page * _DEALS_PAGE_SIZE
    for trade in trades[start:start + _DEALS_PAGE_SIZE]:
        token = _deal_token(trade)
        price = manager.last_prices.get(trade["symbol"])
        if section == "open":
            pnl = manager.trade_unrealized_pnl(trade, price) if price is not None else None
            measure = f"PnL {pnl:+.2f} USDT" if pnl is not None else "PnL нет данных"
        else:
            measure = f"Entry {float(trade['entry_price']):g} · маржа при входе {float(trade['stake_usdt']):.2f}"
        lines.append(
            f"• <code>{escape(trade['symbol'])}</code> {_strategy_name(trade.get('strategy_id'))} "
            f"{trade.get('side', '').upper()} · {measure}"
        )
    if not trades:
        lines.append("Сделок в этом разделе нет.")
    rows = [
        [InlineKeyboardButton(text=f"{escape(t['symbol'])} · {_strategy_name(t.get('strategy_id'))} · {t.get('side','').upper()}", callback_data=f"deal:view:{_deal_token(t)}")]
        for t in trades[start:start + _DEALS_PAGE_SIZE]
    ]
    rows.append([
        InlineKeyboardButton(text="OPEN", callback_data="deals:open:0"),
        InlineKeyboardButton(text="PENDING", callback_data="deals:pending:0"),
    ])
    rows.append([
        InlineKeyboardButton(text="Назад", callback_data=f"deals:{section}:{max(0, page - 1)}"),
        InlineKeyboardButton(text=f"{page + 1}/{page_count}", callback_data=f"deals:{section}:{page}"),
        InlineKeyboardButton(text="Вперёд", callback_data=f"deals:{section}:{min(page_count - 1, page + 1)}"),
    ])
    rows.append([InlineKeyboardButton(text="На главную", callback_data="dashboard")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def _deal_card(runtime: RuntimeController, trade: dict) -> tuple[str, InlineKeyboardMarkup]:
    manager = runtime.engine.trade_manager
    status = str(trade.get("status", "unknown")).upper()
    symbol = escape(str(trade.get("symbol", "нет данных")))
    strategy = _strategy_name(str(trade.get("strategy_id", "")))
    side = str(trade.get("side", "нет данных")).upper()
    price = manager.last_prices.get(str(trade.get("symbol", "")).upper())
    commission_model = str(trade.get("commission_model") or "LEGACY_SAVED_RATE")
    applied_fee_rate = trade.get("applied_fee_rate")
    if applied_fee_rate is None:
        applied_fee_rate = trade.get("fee_rate") or 0.0
    if trade.get("maker_fee_rate") is not None and trade.get("taker_fee_rate") is not None:
        commission_tariffs = (
            f"Maker {float(trade['maker_fee_rate']) * 100:.4f}% / "
            f"Taker {float(trade['taker_fee_rate']) * 100:.4f}%"
        )
    else:
        commission_tariffs = "исходные тарифы не сохранены"
    lines = [
        f"<b>{symbol} · {strategy} · {side}</b>",
        f"ID: <code>{escape(str(trade.get('signal_id', 'нет данных')))}</code>",
        f"Статус: <b>{status}</b>",
        f"Создана: {_date_label(trade.get('created_at'))}",
        f"Entry: {float(trade.get('entry_price') or 0):g} · текущая цена: {price if price is not None else 'нет данных'}",
        f"TP: {float(trade.get('take_profit') or 0):g} · SL: {float(trade.get('stop_loss') or 0):g}",
    ]
    if status == "OPEN":
        notional = float(trade.get("position_notional_usdt") or trade.get("stake_usdt") or 0)
        pnl = manager.trade_unrealized_pnl(trade, price) if price is not None else None
        lines.extend([
            f"Плечо: {float(trade.get('leverage') or 1):g}x · маржа: {float(trade.get('stake_usdt') or 0):.2f} USDT",
            f"Номинал: {notional:.2f} USDT · плавающий PnL: {f'{pnl:+.4f} USDT' if pnl is not None else 'нет данных'}",
            f"Комиссия {escape(commission_model)}: применено "
            f"{float(applied_fee_rate) * 100:.4f}% на вход/выход; {commission_tariffs}",
            f"Комиссия входа: {float(trade.get('entry_fee_usdt') or 0):.6f} USDT · ожидаемая комиссия выхода: "
            + (f"{notional * float(price) / float(trade.get('entry_fill_price') or trade.get('entry_price')) * float(applied_fee_rate):.6f} USDT" if price is not None else "нет данных"),
            f"Wall: {_wall_side_label(trade.get('wall_side', ''))} {float(trade.get('wall_price') or 0):g} · {escape(str(trade.get('wall_id') or 'нет ID'))}",
        ])
        rows = [
            [InlineKeyboardButton(text="Закрыть сделку", callback_data=f"deal:confirm_close:{_deal_token(trade)}")],
            [InlineKeyboardButton(text="Изменить TP", callback_data=f"deal:edit_tp:{_deal_token(trade)}"), InlineKeyboardButton(text="Изменить SL", callback_data=f"deal:edit_sl:{_deal_token(trade)}")],
            [InlineKeyboardButton(text="К OPEN", callback_data="deals:open:0")],
        ]
    elif status == "PENDING":
        distance = abs(float(price) - float(trade["entry_price"])) / float(trade["entry_price"]) * 10000 if price is not None else None
        lines.extend([
            f"Стабильная стена: {_wall_side_label(trade.get('wall_side', ''))} {float(trade.get('wall_price') or 0):g} · объём {float(trade.get('wall_size') or 0):g} · ratio {float(trade.get('wall_ratio') or 0):g}x",
            f"Расстояние до Entry: {f'{distance:.2f} bps' if distance is not None else 'нет данных'}",
            f"Триггер: {'ARMED' if trade.get('entry_armed') else 'WAITING'} · направление: {escape(str(trade.get('entry_trigger_direction') or 'нет данных'))}",
            f"Маржа при активации: {float(trade.get('stake_usdt') or 0):.2f} USDT · "
            f"сейчас не резервируется · плечо {float(trade.get('leverage') or 1):g}x",
            "Исторический уровень: "
            + (
                f"{float(trade['historical_level_price']):g} · "
                f"{escape(str(trade.get('historical_level_type') or 'Нет данных'))} · "
                f"{escape(str(trade.get('historical_level_timeframe') or 'Нет данных'))} · "
                f"{trade.get('historical_level_touch_count', 'Нет данных')} кас. · "
                f"дистанция {float(trade['historical_level_distance_bps']):.2f} б.п."
                if all(trade.get(key) is not None for key in (
                    "historical_level_price", "historical_level_timeframe",
                    "historical_level_type", "historical_level_touch_count",
                    "historical_level_distance_bps",
                )) else "Нет данных (эти поля не сохраняются в VirtualTrade)"
            ),
            (
                f"Combined выбрал: {_strategy_name(str(trade.get('level_policy_strategy_id')))}"
                if trade.get("strategy_id") == "combined" else
                f"Политика уровней: {_strategy_name(str(trade.get('level_policy_strategy_id')))}"
                if trade.get("level_policy_strategy_id") else "Политика уровней: нет данных"
            ),
            f"Диагностика: reference={trade.get('entry_previous_price') if trade.get('entry_previous_price') is not None else 'нет данных'}; wall_id={escape(str(trade.get('wall_id') or 'нет данных'))}",
        ])
        rows = [[InlineKeyboardButton(text="Отменить план", callback_data=f"deal:confirm_cancel:{_deal_token(trade)}")], [InlineKeyboardButton(text="К PENDING", callback_data="deals:pending:0")]]
    else:
        lines.extend([
            f"Стена: {escape(str(trade.get('wall_side', '')).upper())} {float(trade.get('wall_price') or 0):g}",
            f"Финансовый результат: {float(trade.get('profit_usdt') or 0):+.4f} USDT",
            f"Причина завершения: {escape(str(trade.get('close_reason') or 'нет данных'))}",
            f"Закрыта: {_date_label(trade.get('closed_at'))}",
        ])
        rows = [[InlineKeyboardButton(text="К OPEN", callback_data="deals:open:0")], [InlineKeyboardButton(text="К PENDING", callback_data="deals:pending:0")]]
    rows.append([InlineKeyboardButton(text="Обновить карточку", callback_data=f"deal:view:{_deal_token(trade)}")])
    rows.append([InlineKeyboardButton(text="В менеджер", callback_data="deals:home")])
    text = "\n".join(lines)
    if len(text) > 4096:
        raise ValueError("Trade card exceeded Telegram message limit")
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _refresh_deal_after_stale(callback: CallbackQuery, runtime: RuntimeController, token: str) -> None:
    if callback.message is None:
        return
    trade = _trade_for_token(runtime, token)
    if trade is not None:
        text, keyboard = _deal_card(runtime, trade)
    else:
        text, keyboard = _deal_list_text(runtime, "open", 0)
    await edit_message_if_changed(callback.message, text, keyboard)


@admin.callback_query(Admin(), F.data == "deals:home")
async def show_deal_manager(callback: CallbackQuery, runtime: RuntimeController, state: FSMContext) -> None:
    await state.clear()
    if callback.message is not None:
        text, keyboard = _deal_list_text(runtime, "open", 0)
        await edit_message_if_changed(callback.message, text, keyboard)
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("deals:"))
async def show_deal_list(callback: CallbackQuery, runtime: RuntimeController, state: FSMContext) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3 or parts[1] not in {"open", "pending"}:
        await callback.answer("Некорректный раздел", show_alert=True)
        return
    try:
        page = max(0, int(parts[2]))
    except ValueError:
        page = 0
    await state.clear()
    if callback.message is not None:
        text, keyboard = _deal_list_text(runtime, parts[1], page)
        await edit_message_if_changed(callback.message, text, keyboard)
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("deal:view:"))
async def show_deal_card(callback: CallbackQuery, runtime: RuntimeController, state: FSMContext) -> None:
    await state.clear()
    trade = _trade_for_token(runtime, callback.data.rsplit(":", 1)[-1])
    if trade is None:
        await callback.answer("Сделка не найдена. Обновите список.", show_alert=True)
        return
    if callback.message is not None:
        text, keyboard = _deal_card(runtime, trade)
        await edit_message_if_changed(callback.message, text, keyboard)
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("deal:confirm_close:"))
async def confirm_close_deal(callback: CallbackQuery, runtime: RuntimeController, state: FSMContext) -> None:
    token = callback.data.rsplit(":", 1)[-1]
    trade = _trade_for_token(runtime, token)
    if trade is None or trade.get("status") != "open":
        await _refresh_deal_after_stale(callback, runtime, token)
        await callback.answer("Сделка уже изменилась. Обновите список.", show_alert=True)
        return
    token = _deal_token(trade)
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            f"Закрыть виртуальную сделку <code>{escape(str(trade['symbol']))}</code> "
            f"{trade['side'].upper()} по текущей цене {runtime.engine.trade_manager.last_prices.get(trade['symbol'], 'нет данных')}? "
            "PnL и комиссия будут рассчитаны штатным механизмом TradeManager.",
            InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Подтвердить закрытие", callback_data=f"deal:close:{token}")],
                [InlineKeyboardButton(text="Отмена", callback_data=f"deal:view:{token}")],
            ]),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("deal:close:"))
async def close_one_deal(callback: CallbackQuery, runtime: RuntimeController, state: FSMContext) -> None:
    token = callback.data.rsplit(":", 1)[-1]
    trade = _trade_for_token(runtime, token)
    if trade is None or trade.get("status") != "open":
        await _refresh_deal_after_stale(callback, runtime, token)
        await callback.answer("Сделка уже изменилась; список обновлён", show_alert=True)
        return
    signal_id = trade["signal_id"]
    try:
        await runtime.close_virtual_trade(signal_id)
    except Exception as error:
        logger.exception("Manual virtual close failed for %s", signal_id)
        trade = _trade_for_token(runtime, _deal_token(trade))
        if callback.message is not None and trade is not None:
            text, keyboard = _deal_card(runtime, trade)
            await edit_message_if_changed(callback.message, f"{escape(str(error))}\n\n{text}", keyboard)
        await callback.answer("Не удалось закрыть; показано актуальное состояние", show_alert=True)
        return
    await callback.answer("Сделка закрыта по доступной виртуальной цене")
    if callback.message is not None:
        text, keyboard = _deal_list_text(runtime, "open", 0)
        await edit_message_if_changed(callback.message, text, keyboard)


@admin.callback_query(Admin(), F.data.startswith("deal:confirm_cancel:"))
async def confirm_cancel_plan(callback: CallbackQuery, runtime: RuntimeController, state: FSMContext) -> None:
    token = callback.data.rsplit(":", 1)[-1]
    trade = _trade_for_token(runtime, token)
    if trade is None or trade.get("status") != "pending":
        await _refresh_deal_after_stale(callback, runtime, token)
        await callback.answer("План уже изменился. Обновите список.", show_alert=True)
        return
    token = _deal_token(trade)
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            f"Отменить PENDING <code>{escape(str(trade['symbol']))}</code> на стену "
            f"{float(trade['wall_price']):g}? Резерв маржи отсутствует, так как план не открыт. Эта стена не будет "
            "снова запланирована в рамках текущего жизненного цикла.",
            InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Подтвердить отмену", callback_data=f"deal:cancel:{token}")],
                [InlineKeyboardButton(text="Назад", callback_data=f"deal:view:{token}")],
            ]),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("deal:cancel:"))
async def cancel_one_plan(callback: CallbackQuery, runtime: RuntimeController, state: FSMContext) -> None:
    token = callback.data.rsplit(":", 1)[-1]
    trade = _trade_for_token(runtime, token)
    if trade is None or trade.get("status") != "pending":
        await _refresh_deal_after_stale(callback, runtime, token)
        await callback.answer("План уже изменился; список обновлён", show_alert=True)
        return
    signal_id = trade["signal_id"]
    try:
        await runtime.cancel_pending_trade(signal_id)
    except Exception as error:
        logger.exception("Manual PENDING cancellation failed for %s", signal_id)
        await callback.answer(f"Отмена не сохранена: {str(error)[:160]}", show_alert=True)
        return
    await callback.answer("PENDING отменён; резерв маржи освобождён")
    if callback.message is not None:
        text, keyboard = _deal_list_text(runtime, "pending", 0)
        await edit_message_if_changed(callback.message, text, keyboard)


@admin.callback_query(Admin(), F.data.regexp(r"^deal:edit_(tp|sl):[0-9a-f]{20}$"))
async def request_open_trade_level(callback: CallbackQuery, runtime: RuntimeController, state: FSMContext) -> None:
    action, token = callback.data.rsplit(":", 2)[1:]
    trade = _trade_for_token(runtime, token)
    if trade is None or trade.get("status") != "open":
        await _refresh_deal_after_stale(callback, runtime, token)
        await callback.answer("Сделка больше не OPEN", show_alert=True)
        return
    await state.update_data(open_trade_signal_id=trade["signal_id"], open_trade_level=action)
    await state.set_state(SettingsInput.waiting_for_open_trade_level)
    if callback.message is not None:
        await callback.message.answer(
            f"Введите новый {action.upper()} цены для <code>{escape(trade['symbol'])}</code>. "
            "Значение должно соответствовать tickSize Bybit и оставаться по правильную сторону текущей цены.",
            reply_markup=kb.cancel_input,
        )
    await callback.answer()


@admin.message(Admin(), StateFilter(SettingsInput.waiting_for_open_trade_level))
async def update_open_trade_level(message: Message, state: FSMContext, runtime: RuntimeController) -> None:
    data = await state.get_data()
    signal_id = data.get("open_trade_signal_id")
    field = data.get("open_trade_level")
    try:
        value = float((message.text or "").strip())
        if not isfinite(value) or value <= 0:
            raise ValueError("Введите положительную цену")
        trade = runtime.engine.trade_manager.find_trade(signal_id)
        if trade is None or trade.get("status") != "open":
            await state.clear()
            if trade is not None:
                text, keyboard = _deal_card(runtime, trade)
                await message.answer("Сделка уже изменилась.\n\n" + text, reply_markup=keyboard)
            else:
                await message.answer("Сделка уже изменилась и больше не OPEN. Откройте менеджер и обновите список.")
            return
        await runtime.update_open_trade_level(signal_id, field=field, value=value)
    except ValueError as error:
        await message.answer(f"Значение не принято: {escape(str(error))}. Повторите ввод или нажмите «Отмена».")
        return
    except Exception as error:
        logger.exception("Could not edit levels for virtual trade %s", signal_id)
        await state.clear()
        await message.answer(f"Уровни не изменены: {escape(str(error))}")
        return
    await state.clear()
    trade = runtime.engine.trade_manager.find_trade(signal_id)
    if trade is not None:
        text, keyboard = _deal_card(runtime, trade)
        await message.answer("TP/SL сохранены в PostgreSQL.\n\n" + text, reply_markup=keyboard)


@admin.callback_query(Admin(), F.data == "pair_statistics")
async def request_pair_statistics(
    callback: CallbackQuery, state: FSMContext, runtime: RuntimeController
) -> None:
    await state.set_state(SettingsInput.waiting_for_pair_statistics)
    pairs = ", ".join(runtime.engine.pair_settings) or "нет настроенных пар"
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            f"<b>Статистика пар</b>\n\nДоступные пары: {pairs}\n"
            "Отправьте символ пары, например <code>BTCUSDT</code>.",
            reply_markup=kb.cancel_input,
        )
    await callback.answer()


@admin.message(Admin(), StateFilter(SettingsInput.waiting_for_pair_statistics))
async def show_pair_statistics(
    message: Message, state: FSMContext, runtime: RuntimeController
) -> None:
    symbol = (message.text or "").strip().upper()
    if symbol not in runtime.engine.pair_settings:
        pairs = ", ".join(runtime.engine.pair_settings) or "нет настроенных пар"
        await message.answer(f"Неизвестная пара. Доступные пары: {pairs}")
        return
    await state.clear()
    await message.answer(
        pair_statistics_text(runtime, symbol), reply_markup=kb.pair_statistics
    )


@admin.callback_query(Admin(), F.data == "engine_start")
async def start_engine(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    try:
        await runtime.start()
        message = "Движок запущен. Запускаются потоки данных включённых пар."
    except RuntimeError as error:
        message = str(error)
    except Exception:
        message = "Не удалось запустить движок: проверьте состояние конфигурации и базы данных."
    await _refresh_dashboard_after_action(callback, runtime)
    await callback.answer(message, show_alert=runtime.engine.mode == EngineMode.STOPPED)


@admin.callback_query(Admin(), F.data == "entries_pause")
async def pause_entries(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    try:
        await runtime.pause_new_entries()
        message = (
            "Входы приостановлены: ожидающие входы отменены, "
            "открытые сделки продолжают сопровождаться."
        )
    except RuntimeError as error:
        message = str(error)
    except Exception:
        message = "Не удалось сохранить режим паузы в базе данных."
    await _refresh_dashboard_after_action(callback, runtime)
    await callback.answer(message, show_alert=runtime.engine.mode == EngineMode.STOPPED)


@admin.callback_query(Admin(), F.data == "entries_resume")
async def resume_entries(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    try:
        await runtime.resume_new_entries()
        message = "Входы разрешены после получения свежих данных и пересчёта стакана."
    except RuntimeError as error:
        message = str(error)
    except Exception:
        message = "Не удалось сохранить режим работы в базе данных."
    await _refresh_dashboard_after_action(callback, runtime)
    await callback.answer(message, show_alert=runtime.engine.mode == EngineMode.STOPPED)


@admin.callback_query(Admin(), F.data == "engine_stop")
async def stop_engine(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    try:
        events = await runtime.stop_all()
        closed = sum(event["event"] == "TRADE_CLOSED" for event in events)
        cancelled = sum(event["event"] == "ENTRY_CANCELLED" for event in events)
        message = f"Остановлено. Закрыто виртуальных сделок: {closed}; отменено входов: {cancelled}."
    except RuntimeError as error:
        message = f"Остановка не завершена: {error}"
    except Exception:
        message = "Остановка не завершена: не удалось сохранить состояние в базе данных."
    await _refresh_dashboard_after_action(callback, runtime)
    await callback.answer(message, show_alert=runtime.engine.mode != EngineMode.STOPPED)


@admin.callback_query(Admin(), F.data == "close_open_trades")
async def close_open_trades(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    try:
        events = await runtime.close_open_trades()
        closed = sum(event["event"] == "TRADE_CLOSED" for event in events)
        message = f"Закрыто открытых виртуальных сделок: {closed}. Движок продолжает работу."
    except RuntimeError as error:
        message = f"Сделки не закрыты: {error}"
    except Exception:
        message = "Сделки не закрыты: не удалось сохранить состояние в базе данных."
    await _refresh_dashboard_after_action(callback, runtime)
    await callback.answer(message, show_alert="не закрыты" in message)


@admin.callback_query(Admin(), F.data == "dashboard")
async def show_dashboard(
    callback: CallbackQuery, runtime: RuntimeController, state: FSMContext
) -> None:
    await state.clear()
    if callback.message is not None:
        await edit_message_if_changed(callback.message, dashboard_text(runtime), reply_markup=kb.main)
    await callback.answer()


@admin.callback_query(Admin(), F.data == "settings_leverage")
async def request_pair_leverage(callback: CallbackQuery, state: FSMContext, runtime: RuntimeController) -> None:
    await state.clear()
    rows = []
    for symbol, settings in runtime.engine.pair_settings.items():
        leverage = settings.leverage or runtime.engine.trading_settings.leverage or 25.0
        rows.append([InlineKeyboardButton(
            text=f"{symbol} · {leverage:g}x",
            callback_data=f"leverage_pair:{symbol}",
        )])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="settings")])
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            "<b>Плечо по торговым парам</b>\n\n"
            "Изменение применяется только к новым сделкам; у созданных сделок "
            "параметры позиции остаются зафиксированными.",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
    await callback.answer()


@admin.callback_query(Admin(), F.data.startswith("leverage_pair:"))
async def choose_pair_leverage(callback: CallbackQuery, state: FSMContext, runtime: RuntimeController) -> None:
    symbol = callback.data.split(":", 1)[1].strip().upper()
    settings = runtime.engine.pair_settings.get(symbol)
    if settings is None:
        await callback.answer("Пара больше не настроена", show_alert=True)
        return
    current = settings.leverage or runtime.engine.trading_settings.leverage or 25.0
    choices = (1, 2, 3, 5, 10, 20, 25, 50, 75, 100, 125)
    rows = [
        [InlineKeyboardButton(
            text=("✓ " if float(value) == float(current) else "") + f"{value}x",
            callback_data=f"leverage_set:{symbol}:{value}",
        ) for value in choices[index:index + 3]]
        for index in range(0, len(choices), 3)
    ]
    rows.append([InlineKeyboardButton(text="Ввести своё значение", callback_data=f"leverage_custom:{symbol}")])
    rows.append([InlineKeyboardButton(text="К списку пар", callback_data="settings_leverage")])
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            f"<b>{escape(symbol)} · плечо {current:g}x</b>\n\nВыберите значение до 125x или введите своё.",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
    await callback.answer()


async def _save_pair_leverage(symbol: str, raw_value: str, runtime: RuntimeController) -> float:
    value = float(raw_value)
    if not 0 < value <= 125:
        raise ValueError("Плечо должно быть больше 0 и не больше 125x")
    current = runtime.engine.pair_settings.get(symbol.upper())
    if current is None:
        raise ValueError("Пара больше не настроена")
    await runtime.update_pair_settings(replace(current, leverage=value))
    return value


@admin.callback_query(Admin(), F.data.startswith("leverage_set:"))
async def set_pair_leverage(callback: CallbackQuery, runtime: RuntimeController) -> None:
    _, symbol, raw_value = callback.data.split(":", 2)
    try:
        value = await _save_pair_leverage(symbol, raw_value, runtime)
    except ValueError as error:
        await callback.answer(str(error), show_alert=True)
        return
    except Exception:
        logger.exception("Could not save leverage for %s", symbol)
        await callback.answer("Не удалось сохранить плечо в PostgreSQL", show_alert=True)
        return
    if callback.message is not None:
        await edit_message_if_changed(
            callback.message,
            f"Плечо {escape(symbol)} сохранено: <b>{value:g}x</b>. Применится к новым сделкам.",
            InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="К списку пар", callback_data="settings_leverage")
            ]]),
        )
    await callback.answer("Сохранено")


@admin.callback_query(Admin(), F.data.startswith("leverage_custom:"))
async def request_custom_leverage(callback: CallbackQuery, state: FSMContext) -> None:
    symbol = callback.data.split(":", 1)[1].strip().upper()
    await state.update_data(leverage_symbol=symbol)
    await state.set_state(SettingsInput.waiting_for_pair_leverage)
    if callback.message is not None:
        await callback.message.answer(
            f"Отправьте плечо для {escape(symbol)} числом от 0 до 125, например <code>17.5</code>.",
            reply_markup=kb.cancel_input,
        )
    await callback.answer()


@admin.message(Admin(), StateFilter(SettingsInput.waiting_for_pair_leverage))
async def set_custom_pair_leverage(message: Message, state: FSMContext, runtime: RuntimeController) -> None:
    data = await state.get_data()
    symbol = str(data.get("leverage_symbol", "")).upper()
    try:
        value = await _save_pair_leverage(symbol, message.text or "", runtime)
    except (ValueError, TypeError) as error:
        await message.answer(f"Некорректное плечо: {escape(str(error))}")
        return
    except Exception:
        logger.exception("Could not save custom leverage for %s", symbol)
        await message.answer("Не удалось сохранить плечо в PostgreSQL.")
        return
    await state.clear()
    await message.answer(
        f"Плечо {escape(symbol)} сохранено: <b>{value:g}x</b>. Применится к новым сделкам.",
        reply_markup=kb.main,
    )


WALLS_PAGE_SIZE = 5
TELEGRAM_TEXT_LIMIT = 4096


def _wall_snapshot(runtime: RuntimeController, symbol: str) -> tuple[dict, dict]:
    engine = runtime.engine
    return (
        engine.get_wall_diagnostics(symbol).get(symbol, {}),
        engine.get_market_data_health(symbol),
    )


def _wall_counts(data: dict) -> tuple[list[dict], list[dict]]:
    walls = [wall for side in ("bid", "ask") for wall in data.get(side, [])]
    stable = [wall for wall in walls if wall.get("status") == "STABLE"]
    candidates = [wall for wall in walls if wall.get("status") == "CANDIDATE"]
    return stable, candidates


def _compact_planner_decision(value: object) -> str:
    decision = str(value or "нет данных")
    if decision.startswith("PENDING создан:"):
        return "PENDING создан"
    if decision.startswith("Рыночные данные:"):
        return "Планировщик ждёт рыночные данные (подробности на главной панели)."
    if len(decision) > 180:
        return "Планировщик вернул подробную причину; проверьте журнал приложения."
    return decision


def _wall_header(symbol: str, data: dict, health: dict, section: str, page: int) -> str:
    stable, candidates = _wall_counts(data)
    sync = "синхронизирован" if data.get("book_synchronized") else "не синхронизирован"
    feed = _feed_label(str(data.get("feed_state", "нет данных")))
    age = health.get("book_age_seconds")
    age_text = f"{age:.2f} с назад" if age is not None else "нет данных"
    label = {"stable": "STABLE", "candidate": "CANDIDATE", "diagnostics": "Диагностика"}[section]
    page_label = f" · стр. {page + 1}" if section != "diagnostics" else ""
    return (
        f"<b>Стены · {escape(symbol)}</b> · <b>{label}</b>{page_label}\n"
        f"STABLE: {len(stable)} · CANDIDATE: {len(candidates)}\n"
        f"WebSocket: {escape(feed)} · стакан: {sync}\n"
        f"Последнее обновление: {age_text} · цена: "
        f"{data.get('price') if data.get('price') is not None else 'нет данных'}\n"
    )


def _planner_condition_line(condition: dict) -> str:
    """Format recorded strategy facts; this function does not evaluate rules."""
    names = {
        "wall_age_at_least_40s": "возраст стены",
        "entry_distance_bps": "дистанция входа",
        "approach_from_valid_side": "сторона подхода",
        "previous_approach_seen": "предыдущий подход",
        "reversal_confirmed": "отскок",
        "price_beyond_wall_buffer": "выход за стену",
        "continuous_confirmation_started": "непрерывность",
        "continuous_confirmation_time": "время подтверждения",
        "risk_levels_valid": "валидность уровней",
        "risk_distance_positive": "риск",
        "stop_target_direction": "направление SL/TP",
        "bounce_reward_to_risk_after_obstacle": "R:R до препятствия",
        "nearest_wall_minimum_age": "минимальный возраст",
        "wall_on_valid_side_of_price": "положение стены",
        "nearest_wall_for_side": "ближайшая стена",
    }
    name = names.get(condition.get("condition"), str(condition.get("condition", "условие")))
    status = "✓" if condition.get("passed") else "✗"
    if "actual_bps" in condition:
        actual = f"{condition['actual_bps']:.2f}/{condition.get('threshold_bps', '—')} bps"
    elif "actual_seconds" in condition:
        threshold = condition.get("threshold_seconds", "—")
        actual = f"{condition['actual_seconds']:.1f}/{threshold} с"
    elif "elapsed_seconds" in condition:
        actual = (
            f"{condition['elapsed_seconds']:.1f}/{condition.get('confirmation_seconds', '—')} с; "
            f"gap {condition.get('actual_gap_seconds') if condition.get('actual_gap_seconds') is not None else '—'}"
            f"/{condition.get('maximum_gap_seconds', '—')} с"
        )
    elif "actual_reward" in condition:
        actual = f"{condition['actual_reward']:.4g}/{condition.get('minimum_reward', 0):.4g} USDT"
    elif "actual_wall_price" in condition:
        actual = (
            f"стена {condition['actual_wall_price']:g}, "
            f"цена {condition['current_price']:g} ({condition.get('wall_side', '?')})"
        )
    elif "actual_selected_wall_id" in condition:
        selected = condition.get("actual_selected_wall_id") or "нет"
        actual = f"выбрана {selected}"
    elif "actual" in condition and isinstance(condition["actual"], (str, int, float)):
        actual = escape(f"{condition['actual']}/{condition.get('threshold', '—')}")
    else:
        actual = str(condition.get("reason", "порог не применён"))
    return f"{status} {name}: {actual}"


def _planner_wall_line(wall: dict) -> str:
    side = "BID" if wall.get("side") == "buy" else "ASK"
    lifecycle = " · CONSUMED" if wall.get("event") == "CONSUMED" else ""
    lines = [
        f"<b>{side} {float(wall.get('price') or 0):.8g}</b>{lifecycle} · "
        f"{float(wall.get('notional') or 0):.4g} USDT · "
        f"{float(wall.get('age_seconds') or 0):.1f} с"
    ]
    strategies = wall.get("strategies") or []
    if not strategies:
        lines.append("  стратегиям не передана")
    for trace in strategies:
        strategy_id = escape(str(trace.get("strategy_id", "?")))
        if not trace.get("evaluated"):
            summary = (trace.get("reasons") or ["не оценивалась"])[0]
            lines.append(f"  {strategy_id}: не оценивалась — {escape(str(summary))}")
            continue
        conditions = trace.get("conditions") or []
        failed = [condition for condition in conditions if not condition.get("passed")]
        chosen = failed if failed else conditions[-1:]
        status = "сигнал" if trace.get("signal_formed") else "нет сигнала"
        if trace.get("signal_formed") and not trace.get("signal_accepted"):
            status += "; стратегия не выбрала стену"
        if trace.get("pending_created"):
            status += "; PENDING создан"
        elif trace.get("pending_preserved"):
            status += "; существующий PENDING сохранён"
        elif trace.get("trade_planner_reason"):
            status += "; TradeManager отказал"
        lines.append(f"  {strategy_id}: стена передана · {status}")
        for condition in chosen:
            lines.append(f"    {_planner_condition_line(condition)}")
        for reason in (trace.get("reasons") or [])[:1]:
            lines.append(f"    {escape(str(reason))}")
        if trace.get("trade_planner_reason") and not trace.get("pending_created"):
            lines.append(f"    {escape(str(trace['trade_planner_reason']))}")
    return "\n".join(lines)


def stable_walls_text(
    runtime: RuntimeController,
    symbol: str | None = None,
    section: str = "stable",
    page: int = 0,
) -> str:
    """Build one bounded page from the shared live scanner diagnostic snapshot."""
    if section not in {"stable", "candidate", "diagnostics"}:
        raise ValueError("Unknown wall diagnostics page")
    pairs = list(runtime.engine.pair_settings)
    if not pairs:
        return "<b>Стабильные стены</b>\nТорговые пары не настроены."
    symbol = (symbol or ("BTCUSDT" if "BTCUSDT" in pairs else pairs[0])).strip().upper()
    if symbol not in runtime.engine.pair_settings:
        symbol = pairs[0]
    page = max(0, int(page))
    data, health = _wall_snapshot(runtime, symbol)
    stable, candidates = _wall_counts(data)

    if section == "diagnostics":
        rejected = data.get("rejected") or {}
        rejected_text = (
            ", ".join(f"{escape(str(key))}: {int(value)}" for key, value in rejected.items())
            if rejected else "нет"
        )
        planner_walls = data.get("planner_wall_decisions") or []
        reconciliation = data.get("planner_reconciliation") or {}
        reconciliation_status = str(reconciliation.get("status", "нет данных")).upper()
        reconciliation_lines = [
            f"Полная сверка: {escape(reconciliation_status)} · "
            f"поколение {escape(str(data.get('scanner_snapshot_generation') or 'нет данных'))} · "
            f"снимок <code>{escape(str(data.get('scanner_snapshot_id') or 'нет данных'))}</code>"
        ]
        reconciliation_strategies = reconciliation.get("strategies") or data.get(
            "planner_reconciliation_by_strategy", {}
        )
        for strategy_id, counts in sorted(reconciliation_strategies.items()):
            if counts.get("status") != "complete":
                reconciliation_lines.append(
                    f"{escape(str(strategy_id))}: {escape(str(counts.get('reason', counts.get('status', 'нет данных'))))}"
                )
                continue
            reconciliation_lines.append(
                f"{escape(str(strategy_id))}: STABLE {counts.get('stable_count', 0)} · "
                f"доступно {counts.get('available_stable_count', 0)} · "
                f"использовано {counts.get('used_stable_count', 0)} · "
                f"ручной блок {counts.get('manual_block_count', 0)} · "
                f"PENDING {counts.get('pending_after', 0)} · "
                f"STABLE без плана {counts.get('stable_without_pending', 0)} · "
                f"PENDING без STABLE {counts.get('pending_without_stable', 0)} · "
                f"создано/отменено {counts.get('pending_created_this_snapshot', 0)}/"
                f"{counts.get('pending_cancelled_this_snapshot', 0)} · "
                f"сохранено при смене стороны {counts.get('pending_preserved_by_price_side', 0)}"
            )
        entry_outcomes = data.get("last_entry_outcomes") or []
        if entry_outcomes:
            outcome_lines = []
            for outcome in entry_outcomes[-5:]:
                outcome_lines.append(
                    f"Вход: {escape(str(outcome.get('event', 'нет данных')))} · "
                    f"{escape(str(outcome.get('strategy_id') or ''))} · "
                    f"{escape(str(outcome.get('reason') or 'без отказа'))}"
                )
            reconciliation_lines.extend(outcome_lines)
        scanner = data.get("scanner_diagnostics") or {}
        medians = scanner.get("side_medians") or {}
        sweep = scanner.get("ratio_sweep") or {}
        thresholds = (5, 10, 15, 20, 30, 50, 100)
        sweep_text = " ".join(
            f"{threshold}:{sweep.get('buy', {}).get(threshold, 0)}/"
            f"{sweep.get('sell', {}).get(threshold, 0)}"
            for threshold in thresholds
        )
        median_buy = medians.get("buy")
        median_sell = medians.get("sell")
        median_text = (
            f"{median_buy:.4g}" if median_buy is not None else "нет"
        ) + "/" + (
            f"{median_sell:.4g}" if median_sell is not None else "нет"
        )
        largest = []
        for level in (scanner.get("largest_levels") or [])[:5]:
            side_label = "BID" if level.get("side") == "buy" else "ASK"
            ratio = level.get("wall_ratio")
            largest.append(
                f"{side_label} {float(level['price']):.8g} "
                f"{float(level['notional']):.4g}USDT "
                f"ratio {float(ratio):.2f}x · {float(level.get('distance_bps', 0)):.2f}bps · "
                f"{escape(str(level.get('rejection') or 'проходит Scanner'))}" if ratio is not None else
                f"{side_label} {float(level['price']):.8g} "
                f"{float(level['notional']):.4g}USDT ratio нет · "
                f"{float(level.get('distance_bps', 0)):.2f}bps · "
                f"{escape(str(level.get('rejection') or 'проходит Scanner'))}"
            )
        total_pages = max(1, (len(planner_walls) + WALLS_PAGE_SIZE - 1) // WALLS_PAGE_SIZE)
        page = min(page, total_pages - 1)
        selected = planner_walls[page * WALLS_PAGE_SIZE:(page + 1) * WALLS_PAGE_SIZE]
        summary = (
            f"Причина статуса: {escape(str(data.get('reason', 'нет данных')))}\n"
            f"Отклонения Scanner: {rejected_text}\n"
            f"Медиана notional BID/ASK: {median_text} USDT\n"
            f"Ratio sweep (порог:BID/ASK): {sweep_text}\n"
            f"Крупнейшие уровни: {escape('; '.join(largest) or 'нет данных')}\n"
            f"Стратегии пары: {escape(', '.join(data.get('planner_strategies') or []) or 'нет данных')}\n"
            f"Trade Planner: {escape(_compact_planner_decision(data.get('planner_decision')))}\n"
            + "\n".join(reconciliation_lines) + "\n"
            f"Оценка стен · стр. {page + 1}/{total_pages}:"
        )
        body = summary + "\n" + ("\n".join(_planner_wall_line(wall) for wall in selected) or "Нет оценённых стабильных стен.")
    else:
        walls = stable if section == "stable" else candidates
        total_pages = max(1, (len(walls) + WALLS_PAGE_SIZE - 1) // WALLS_PAGE_SIZE)
        page = min(page, total_pages - 1)
        selected = walls[page * WALLS_PAGE_SIZE:(page + 1) * WALLS_PAGE_SIZE]
        if not data.get("book_synchronized"):
            body = (
                "стакан не синхронизирован. Стены по прежнему стакану не показываются.\n"
                f"Причина: {escape(str(data.get('reason', 'ожидание синхронизации')))}"
            )
        elif not selected:
            body = "Список пуст."
        else:
            rows = []
            for wall in selected:
                side = "BID" if wall.get("side") == "buy" else "ASK"
                rows.append(
                    f"{side} <code>{float(wall['price']):.8g}</code> · "
                    f"<b>{float(wall['notional']):.4g} USDT</b> · "
                    f"{float(wall['distance_bps']):.2f} bps · "
                    f"{float(wall['age_seconds']):.1f} с · "
                    f"Δ {float(wall['change_notional']):+.4g} USDT"
                )
            body = "\n".join(rows)

    text = _wall_header(symbol, data, health, section, page) + "\n" + body
    if len(text) > TELEGRAM_TEXT_LIMIT:
        # Pages are bounded to five numeric rows and all free-form diagnostic
        # strings are compacted above. Treat a violated invariant as a bug.
        raise AssertionError(f"Wall diagnostics page exceeds Telegram limit: {len(text)}")
    return text


def stable_walls_keyboard(
    runtime: RuntimeController, symbol: str, section: str, page: int,
    pair_page: int = 0,
) -> InlineKeyboardMarkup:
    data, _health = _wall_snapshot(runtime, symbol)
    stable, candidates = _wall_counts(data)
    total = (
        len(stable if section == "stable" else candidates)
        if section != "diagnostics"
        else len(data.get("planner_wall_decisions") or [])
    )
    page_count = max(1, (total + WALLS_PAGE_SIZE - 1) // WALLS_PAGE_SIZE)
    page = min(max(0, page), page_count - 1)
    symbols = sorted(runtime.engine.pair_settings)
    pair_page_count = max(1, (len(symbols) + _PAIR_SETTINGS_PAGE_SIZE - 1) // _PAIR_SETTINGS_PAGE_SIZE)
    pair_page = max(0, min(int(pair_page), pair_page_count - 1))
    legacy_pair_callbacks = pair_page_count == 1
    pair_markup = kb.paginated_pair_keyboard(
        symbols, pair_page,
        lambda pair: (
            f"walls:{pair}:{section}:0" if legacy_pair_callbacks
            else f"walls:{pair}:{section}:0:{pair_page}"
        ),
        lambda target: (
            f"walls:{symbol}:{section}:{target}" if legacy_pair_callbacks
            else f"wallspairs:{symbol}:{section}:{page}:{target}"
        ),
        "dashboard",
        page_size=_PAIR_SETTINGS_PAGE_SIZE, columns=2,
        labels={pair: ("✓ " if pair == symbol else "") + pair for pair in symbols},
        back_label="На главную",
    )
    pair_rows = [list(row) for row in pair_markup.inline_keyboard[:-2]]
    pair_nav_rows = [list(row) for row in pair_markup.inline_keyboard[-2:]]
    rows = pair_rows
    def wall_callback(target_section: str, target_page: int) -> str:
        suffix = "" if legacy_pair_callbacks else f":{pair_page}"
        return f"walls:{symbol}:{target_section}:{target_page}{suffix}"

    rows.append([
        InlineKeyboardButton(text=f"STABLE · {len(stable)}", callback_data=wall_callback("stable", 0)),
        InlineKeyboardButton(text=f"CANDIDATE · {len(candidates)}", callback_data=wall_callback("candidate", 0)),
    ])
    rows.append([InlineKeyboardButton(text="Диагностика", callback_data=wall_callback("diagnostics", 0))])
    rows.append([
        InlineKeyboardButton(text="Назад", callback_data=wall_callback(section, max(0, page - 1))),
        InlineKeyboardButton(text="Вперёд", callback_data=wall_callback(section, min(page_count - 1, page + 1))),
    ])
    rows.append([InlineKeyboardButton(
        text="Обновить",
        callback_data=(
            f"walls:{symbol}:{section}:{page}" if legacy_pair_callbacks
            else f"walls:{symbol}:{section}:{page}:{pair_page}"
        ),
    )])
    rows.extend(pair_nav_rows)
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_stable_walls(callback: CallbackQuery, runtime: RuntimeController,
                               symbol: str, section: str, page: int,
                               answer: str | None = None,
                               pair_page: int = 0) -> None:
    if not runtime.engine.pair_settings:
        if callback.message is not None:
            await edit_message_if_changed(callback.message, "<b>Стабильные стены</b>\nТорговые пары не настроены.", kb.main)
        await callback.answer("Пары не настроены")
        return
    symbol = symbol.strip().upper()
    if symbol not in runtime.engine.pair_settings:
        symbol = "BTCUSDT" if "BTCUSDT" in runtime.engine.pair_settings else next(iter(runtime.engine.pair_settings))
    page = max(0, int(page))
    text = stable_walls_text(runtime, symbol, section, page)
    markup = stable_walls_keyboard(runtime, symbol, section, page, pair_page)
    if callback.message is not None:
        await edit_message_if_changed(callback.message, text, markup)
    await callback.answer(answer or "")


@admin.callback_query(Admin(), F.data == "stable_walls")
async def show_stable_walls(callback: CallbackQuery, runtime: RuntimeController) -> None:
    pairs = runtime.engine.pair_settings
    if not pairs:
        await callback.answer("Пары не настроены", show_alert=True)
        return
    symbol = "BTCUSDT" if "BTCUSDT" in pairs else next(iter(pairs))
    await _render_stable_walls(callback, runtime, symbol, "stable", 0)


@admin.callback_query(Admin(), F.data.startswith("walls:"))
async def navigate_stable_walls(callback: CallbackQuery, runtime: RuntimeController) -> None:
    try:
        parts = callback.data.split(":")
        if len(parts) not in {4, 5}:
            raise ValueError("wrong callback arity")
        _prefix, symbol, section, raw_page = parts[:4]
        page = int(raw_page)
        pair_page = int(parts[4]) if len(parts) == 5 else 0
    except (AttributeError, ValueError):
        await callback.answer("Некорректная навигация", show_alert=True)
        return
    answer = None
    if section not in {"stable", "candidate", "diagnostics"}:
        await callback.answer("Неизвестный раздел", show_alert=True)
        return
    if page < 0:
        page = 0
        answer = "Это первая страница"
    await _render_stable_walls(callback, runtime, symbol, section, page, answer, pair_page)


@admin.callback_query(Admin(), F.data.startswith("wallspairs:"))
async def navigate_stable_wall_pairs(callback: CallbackQuery, runtime: RuntimeController) -> None:
    try:
        _, symbol, section, raw_page, raw_pair_page = (callback.data or "").split(":", 4)
        page, pair_page = int(raw_page), int(raw_pair_page)
    except (AttributeError, ValueError):
        await callback.answer("Некорректная страница списка пар", show_alert=True)
        return
    if section not in {"stable", "candidate", "diagnostics"}:
        await callback.answer("Неизвестный раздел", show_alert=True)
        return
    await _render_stable_walls(
        callback, runtime, symbol, section, page, pair_page=pair_page,
    )
