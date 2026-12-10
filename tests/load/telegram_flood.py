#!/usr/bin/env python3
"""Нагрузочный сценарий с текстом, фото, альбомами и опросами в тестовом канале."""

import argparse
import asyncio
import logging
import math
import os
import struct
import uuid
import zlib
from copy import copy
from pathlib import Path
from tempfile import TemporaryDirectory

from telethon import TelegramClient, functions, types
from telethon.errors import FloodWaitError, RPCError

SESSIONS_DIR = Path(__file__).resolve().parents[2] / "sessions"
logger = logging.getLogger("telegram_flood")


def parse_chat(value: str) -> int | str:
    try:
        return int(value)
    except ValueError:
        return "@" + value.lstrip("@")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chat", required=True, type=parse_chat, help="Имя или ID тестового канала-источника.")
    parser.add_argument("--count", type=int, default=5, help="Число циклов по четыре публикации. По умолчанию: 5.")
    parser.add_argument("--concurrency", type=int, default=1, help="Максимум одновременных циклов. По умолчанию: 1.")
    parser.add_argument(
        "--interval", type=float, default=1, help="Пауза между действиями внутри цикла в секундах. По умолчанию: 1."
    )
    parser.add_argument(
        "--action-delay",
        type=float,
        default=3,
        help="Пауза между фазами публикации, редактирования и удаления. По умолчанию: 3.",
    )
    parser.add_argument(
        "--publish-only", action="store_true", help="Только публиковать, например для теста догоняющего."
    )
    parser.add_argument(
        "--album-delete",
        choices=("partial", "all"),
        default="partial",
        help="Удалить фото альбома по одному с паузой (partial) или за один запрос (all).",
    )
    parser.add_argument("--session", default="flood_telethon", help="Имя отдельной Telethon-сессии без .session.")
    args = parser.parse_args()

    if args.count < 1:
        parser.error("--count должен быть положительным")
    if args.concurrency < 1:
        parser.error("--concurrency должен быть положительным")
    for name, delay in (("--interval", args.interval), ("--action-delay", args.action_delay)):
        if not math.isfinite(delay) or delay < 0:
            parser.error(f"{name} должен быть конечным неотрицательным числом")
    if (
        Path(args.session).name != args.session
        or args.session in {"", ".", "..", "telethon-user", "user"}
        or args.session.endswith(".session")
    ):
        parser.error("--session должно быть именем отдельной тестовой сессии без расширения")
    return args


def make_photo(path: Path, rgb: tuple[int, int, int]) -> Path:
    """Создаёт цветное тестовое PNG без внешних зависимостей."""
    size = 128

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    scanlines = (b"\0" + bytes(rgb) * size) * size
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b"")
    path.write_bytes(png)
    return path


async def telegram_call(operation, *args, **kwargs):
    while True:
        try:
            return await operation(*args, **kwargs)
        except FloodWaitError as error:
            logger.warning("Telegram rate limited the request. Retrying in %s seconds", error.seconds)
            await asyncio.sleep(error.seconds)


async def run_cycle(
    client,
    target,
    marker: str,
    args: argparse.Namespace,
    photos: tuple[Path, Path, Path],
    publication_lock: asyncio.Lock,
) -> None:
    async def publish(operation, *values, **options):
        async with publication_lock:
            return await telegram_call(operation, target, *values, parse_mode=None, **options)

    photo_path, *album_paths = photos
    text = await publish(client.send_message, f"{marker} текст")
    logger.info("%s posted text message %s", marker, text.id)
    await asyncio.sleep(args.interval)

    photo = await publish(client.send_file, photo_path, caption=f"{marker} фото")
    logger.info("%s posted photo %s", marker, photo.id)
    await asyncio.sleep(args.interval)

    album = await publish(
        client.send_file,
        album_paths,
        caption=[f"{marker} альбом: первое фото", f"{marker} альбом: второе фото"],
    )
    group_ids = {message.grouped_id for message in album if message is not None}
    if (
        len(album) != len(album_paths)
        or len(group_ids) != 1
        or None in group_ids
        or any(message is None or not isinstance(message.media, types.MessageMediaPhoto) for message in album)
    ):
        raise RuntimeError(f"{marker} Telegram did not return a single photo album with {len(album_paths)} items")
    album_ids = [message.id for message in album]
    first_id = min(album_ids)
    if sorted(album_ids) != list(range(first_id, first_id + len(album_paths))):
        raise RuntimeError(f"{marker} other messages appeared between album items: {album_ids}")
    logger.info("%s posted album grouped_id=%s messages=%s", marker, next(iter(group_ids)), album_ids)
    await asyncio.sleep(args.interval)

    poll = types.Poll(
        id=0,
        hash=0,
        question=types.TextWithEntities(text=f"{marker} опрос: всё работает?", entities=[]),
        answers=[
            types.PollAnswer(text=types.TextWithEntities(text="Да", entities=[]), option=b"0"),
            types.PollAnswer(text=types.TextWithEntities(text="Нет", entities=[]), option=b"1"),
        ],
    )
    poll_message = await publish(client.send_file, types.InputMediaPoll(poll=poll))
    logger.info("%s posted poll %s", marker, poll_message.id)

    if args.publish_only:
        return

    await asyncio.sleep(args.action_delay)
    for kind, caption, message_id in (
        ("text", "текст", text.id),
        ("photo", "фото", photo.id),
        ("first album photo", "альбом: первое фото", album_ids[0]),
        ("second album photo", "альбом: второе фото", album_ids[1]),
    ):
        await telegram_call(client.edit_message, target, message_id, f"{marker} {caption} изменён", parse_mode=None)
        logger.info("%s edited %s %s", marker, kind, message_id)
        await asyncio.sleep(args.interval)

    closed_poll = copy(poll_message.media.poll)
    closed_poll.closed = True
    await telegram_call(
        client,
        functions.messages.EditMessageRequest(
            peer=target, id=poll_message.id, media=types.InputMediaPoll(poll=closed_poll)
        ),
    )
    logger.info("%s closed poll %s", marker, poll_message.id)

    await asyncio.sleep(args.action_delay)
    if args.album_delete == "partial":
        await telegram_call(client.delete_messages, target, [album_ids[0]])
        logger.info("%s partially deleted album: removed %s, kept %s", marker, *album_ids)
        await asyncio.sleep(args.action_delay)
        album_ids = album_ids[1:]

    for ids in ([text.id], [photo.id], album_ids, [poll_message.id]):
        await telegram_call(client.delete_messages, target, ids)
        logger.info("%s deleted messages %s", marker, ids)
        await asyncio.sleep(args.interval)


async def run(args: argparse.Namespace) -> None:
    api_id = os.environ.get("TELEGRAM_API_ID")
    api_hash = os.environ.get("TELEGRAM_API_HASH")
    if not api_id or not api_hash:
        raise SystemExit("Укажи TELEGRAM_API_ID и TELEGRAM_API_HASH. Для .env используй uv run --env-file .env.")

    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(SESSIONS_DIR / args.session), int(api_id), api_hash, flood_sleep_threshold=0)

    with TemporaryDirectory(prefix="telegram-load-") as directory:
        folder = Path(directory)
        photos = (
            make_photo(folder / "photo.png", (219, 78, 81)),
            make_photo(folder / "album-1.png", (65, 153, 106)),
            make_photo(folder / "album-2.png", (55, 122, 209)),
        )
        await run_load(client, args, photos)


async def run_load(client, args: argparse.Namespace, photos: tuple[Path, Path, Path]) -> None:
    async with client:
        if isinstance(args.chat, int):
            await client.get_dialogs()
        channel = await client.get_entity(args.chat)
        if not isinstance(channel, types.Channel) or not channel.broadcast:
            raise SystemExit("--chat должен указывать на тестовый Telegram-канал")

        target = await client.get_input_entity(channel)
        run_id = uuid.uuid4().hex[:8]
        parallel = min(args.concurrency, args.count)
        logger.info(
            "Run %s started: %d cycles, up to %d concurrent, channel %s", run_id, args.count, parallel, channel.id
        )
        cycles = iter(range(1, args.count + 1))
        publication_lock = asyncio.Lock()

        async def worker():
            for index in cycles:
                await run_cycle(client, target, f"[load:{run_id}:{index}]", args, photos, publication_lock)
                if index < args.count:
                    await asyncio.sleep(args.interval)

        async with asyncio.TaskGroup() as workers:
            for _ in range(parallel):
                workers.create_task(worker())
        logger.info("Run %s completed: %d cycles", run_id, args.count)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(run(parse_args()))
    except* (RPCError, RuntimeError, ValueError) as errors:
        raise SystemExit(f"Load scenario failed: {errors.exceptions[0]}") from None
