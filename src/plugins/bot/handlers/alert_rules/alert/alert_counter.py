from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import text

from alerts.configs import AlertCounterHistory
from common.links import get_message_link
from common.text import get_words
from db import AsyncSessionLocal
from models import AlertHistory
from plugins.bot.constants.settings import FORMAT_TIMESTAMP
from plugins.bot.handlers.alert_rules.common.constants import (
    ALERT_COUNTER_MAX_MESSAGES,
    ALERT_COUNTER_MAX_WORDS,
    ALERT_RULE_DETAIL_PATH,
    SINGULAR_ALERT_RULE_TITLE,
)
from plugins.bot.handlers.category.message import GET_CATEGORY_MESSAGE_PATH
from plugins.bot.menu import Menu
from plugins.bot.menu_text import get_menu_text
from plugins.bot.utils.links import get_channel_formatted_link

FIRING_REGEX_ALERT_RULE_CATEGORY = "В категории {category_link}"
FIRING_REGEX_ALERT_RULE_TITLE = "За последние {interval} мин. опубликовано сообщений: {amount} шт."

_HISTORY_SQL = text("""
    SELECT
        mh.category_id,
        mh.category_message_id,
        mh.category_message_rewritten,
        mh.data,
        s.title_alias,
        s.title
    FROM message_history mh
    JOIN source s ON s.id = mh.source_id
    WHERE mh.created_at > :start_ts
      AND mh.created_at < :end_ts
      AND mh.category_message_id IS NOT NULL
      AND mh.repeat_history_id IS NULL
      AND mh.deleted_at IS NULL
      AND (
        (
          mh.data->'last_message_without_error' IS NOT NULL
          AND (
            mh.data->'last_message_without_error'->'category'->>'text' IS NOT NULL
            OR mh.data->'last_message_without_error'->'category'->>'caption' IS NOT NULL
          )
        )
        OR (
          mh.data->'last_message_without_error' IS NULL
          AND (
            mh.data->'first_message'->'category'->>'text' IS NOT NULL
            OR mh.data->'first_message'->'category'->>'caption' IS NOT NULL
          )
        )
      )
      AND (:category_id::bigint IS NULL OR mh.category_id = :category_id)
    ORDER BY mh.id DESC
""")

_COUNT_SQL = text("""
    SELECT COUNT(*) FROM (
        SELECT 1
        FROM message_history mh
        WHERE mh.created_at > :start_ts
          AND mh.created_at < :end_ts
          AND mh.category_message_id IS NOT NULL
          AND mh.repeat_history_id IS NULL
          AND mh.deleted_at IS NULL
          AND (
            (
              mh.data->'last_message_without_error' IS NOT NULL
              AND (
                mh.data->'last_message_without_error'->'category'->>'text' IS NOT NULL
                OR mh.data->'last_message_without_error'->'category'->>'caption' IS NOT NULL
              )
            )
            OR (
              mh.data->'last_message_without_error' IS NULL
              AND (
                mh.data->'first_message'->'category'->>'text' IS NOT NULL
                OR mh.data->'first_message'->'category'->>'caption' IS NOT NULL
              )
            )
          )
          AND (:category_id::bigint IS NULL OR mh.category_id = :category_id)
    ) sub
""")


async def get_alert_counter_messages(
    menu: Menu,
    alert_obj: AlertHistory,
    firing_right_now: bool,
):
    alert_data = AlertCounterHistory(**alert_obj.data)

    end_ts = alert_obj.fired_at
    start_ts = end_ts - timedelta(minutes=alert_data.count_interval)
    params = dict(start_ts=start_ts, end_ts=end_ts, category_id=alert_obj.category_id)

    async with AsyncSessionLocal() as session:
        total = (await session.execute(_COUNT_SQL, params)).scalar()
        pagination = menu.set_pagination(total_items=total, size=ALERT_COUNTER_MAX_MESSAGES)
        _HISTORY_SQL.bindparams(**params).columns()
        category_messages = (
            await session.execute(
                text(str(_HISTORY_SQL.text) + " LIMIT :limit OFFSET :offset"),
                {**params, "limit": pagination.size, "offset": pagination.offset},
            )
        ).all()

    menu.add_row_many_buttons(
        *(
            (
                f"#{n}",
                GET_CATEGORY_MESSAGE_PATH.format(
                    category_id=row.category_id,
                    message_id=row.category_message_id,
                ),
            )
            for n, row in enumerate(category_messages, 1)
        )
    )

    title = FIRING_REGEX_ALERT_RULE_TITLE.format(
        interval=alert_data.count_interval,
        amount=alert_data.actual_amount_messages,
    )
    if alert_obj.category_id:
        category_link = await get_channel_formatted_link(alert_obj.category_id)
        title = (
            FIRING_REGEX_ALERT_RULE_CATEGORY.format(category_link=category_link)
            + f" {title.lower()}"
        )

    if firing_right_now:
        menu.add_row_button_after_pagination(
            text=SINGULAR_ALERT_RULE_TITLE,
            path=ALERT_RULE_DETAIL_PATH.format(rule_id=alert_obj.alert_rule_id),
            new=True,
        )
        menu.set_footer_buttons = False
    else:
        title = f"__{alert_obj.fired_at.strftime(FORMAT_TIMESTAMP)}__\n\n" + title

    category_messages_text = _get_category_messages_texts(category_messages)
    return get_menu_text(
        title=title,
        content="\n\n".join(category_messages_text),
    )


def _get_category_messages_texts(rows) -> list[str]:
    lines = []
    for n, row in enumerate(rows, 1):
        line_num = 2 if row.category_message_rewritten else 0
        if short_text := get_short_text(row.data, line=line_num):
            url = get_message_link(
                chat_id=row.category_id,
                message_id=row.category_message_id,
            )
            link = f"**[>>>]({url})**"
            title = row.title_alias or row.title
            lines.append(f"`#{n}` **{title}**: {short_text} {link}")

    return lines


def get_short_text(data: dict, line: int) -> str:
    if not data or not (
        message_data := ((data.get("last_message_without_error") or data.get("first_message")).get("category"))
    ):
        return ""

    if "_" not in message_data:
        return ""

    message_data = dict(message_data)
    message_data.pop("_")
    message = SimpleNamespace(**message_data)
    text = message.text or message.caption
    if text:
        words = get_words(text=text, line=line)
        return " ".join(words[:ALERT_COUNTER_MAX_WORDS]).rstrip(".,:;?!\"'`)(") + (
            "…" if len(words) > ALERT_COUNTER_MAX_WORDS else ""
        )

    return ""
