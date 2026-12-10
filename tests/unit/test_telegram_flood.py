import asyncio
from argparse import Namespace
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from telethon import functions, types
from telethon.errors import FloodWaitError

from tests.load import telegram_flood


def album_photo(message_id, group_id):
    return SimpleNamespace(
        id=message_id,
        grouped_id=group_id,
        media=types.MessageMediaPhoto(photo=types.PhotoEmpty(message_id)),
    )


@pytest.mark.parametrize(("publish_only", "album_delete"), [(True, "partial"), (False, "partial"), (False, "all")])
async def test_load_cycle_publishes_all_message_types_and_only_mutates_its_own_posts(
    tmp_path, publish_only, album_delete
):
    target = types.InputPeerChannel(channel_id=1, access_hash=2)
    client = AsyncMock()
    client.send_message.return_value = SimpleNamespace(id=10)
    poll = types.Poll(
        id=24,
        hash=0,
        question=types.TextWithEntities(text="Test?", entities=[]),
        answers=[],
    )
    client.send_file.side_effect = [
        SimpleNamespace(id=11),
        [album_photo(12, 710), album_photo(13, 710)],
        SimpleNamespace(id=14, media=SimpleNamespace(poll=poll)),
    ]
    photos = tuple(telegram_flood.make_photo(tmp_path / f"{i}.png", (i, 0, 0)) for i in range(3))
    args = Namespace(interval=0, action_delay=0, publish_only=publish_only, album_delete=album_delete)

    await telegram_flood.run_cycle(client, target, "[load:test:1]", args, photos, asyncio.Lock())

    client.send_message.assert_awaited_once_with(target, "[load:test:1] текст", parse_mode=None)
    assert client.send_file.await_args_list[:2] == [
        call(target, photos[0], caption="[load:test:1] фото", parse_mode=None),
        call(
            target,
            list(photos[1:]),
            caption=["[load:test:1] альбом: первое фото", "[load:test:1] альбом: второе фото"],
            parse_mode=None,
        ),
    ]
    input_poll = client.send_file.await_args.args[1]
    assert isinstance(input_poll, types.InputMediaPoll)
    assert input_poll.poll.question.text.startswith("[load:test:1]")
    assert len(input_poll.poll.answers) == 2
    assert len({path.read_bytes() for path in photos}) == 3
    assert all(path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n") for path in photos)

    if publish_only:
        client.edit_message.assert_not_awaited()
        client.assert_not_awaited()
        client.delete_messages.assert_not_awaited()
    else:
        assert [args.args[1] for args in client.edit_message.await_args_list] == [10, 11, 12, 13]
        assert client.edit_message.await_args == call(
            target, 13, "[load:test:1] альбом: второе фото изменён", parse_mode=None
        )
        request = client.await_args.args[0]
        assert isinstance(request, functions.messages.EditMessageRequest)
        assert request.id == 14 and request.media.poll.id == poll.id and request.media.poll.closed
        assert not poll.closed
        deleted = [args.args[1] for args in client.delete_messages.await_args_list]
        if album_delete == "partial":
            assert deleted == [[12], [10], [11], [13], [14]]
        else:
            assert deleted == [[10], [11], [12, 13], [14]]


async def test_flood_wait_retries_the_same_action(mocker):
    sleep = mocker.patch.object(telegram_flood.asyncio, "sleep")
    operation = AsyncMock(side_effect=[FloodWaitError(request=None, capture=2), "sent"])

    assert await telegram_flood.telegram_call(operation, "test") == "sent"
    sleep.assert_awaited_once_with(2)
    assert operation.await_args_list == [call("test"), call("test")]


async def test_load_caps_parallel_cycles_and_runs_each_once(mocker):
    client = AsyncMock()
    client.get_entity.return_value = types.Channel(
        id=1, title="Test", photo=types.ChatPhotoEmpty(), date=None, broadcast=True
    )
    args = Namespace(chat="@test", count=8, concurrency=3, interval=0)
    reached_limit = asyncio.Event()
    release = asyncio.Event()
    active = 0
    peak = 0
    indices = []

    async def cycle(_client, _target, marker, _args, _photos, _publication_lock):
        nonlocal active, peak
        indices.append(int(marker.rstrip("]").rsplit(":", 1)[1]))
        active += 1
        peak = max(peak, active)
        if active == args.concurrency:
            reached_limit.set()
        await release.wait()
        await asyncio.sleep(0)
        active -= 1

    mocker.patch.object(telegram_flood, "run_cycle", side_effect=cycle)
    task = asyncio.create_task(telegram_flood.run_load(client, args, ()))
    try:
        await asyncio.wait_for(reached_limit.wait(), timeout=1)
        assert len(indices) == 3
    finally:
        release.set()
        await asyncio.wait_for(task, timeout=1)

    assert peak == 3
    assert sorted(indices) == list(range(1, 9))
    client.__aenter__.assert_awaited_once()
    client.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("group_ids", [(71,), (None, None), (71, 72)])
async def test_load_rejects_incomplete_or_ungrouped_album(group_ids, tmp_path):
    client = AsyncMock()
    client.send_file.side_effect = [
        SimpleNamespace(id=11),
        [album_photo(i, group_id) for i, group_id in enumerate(group_ids, start=12)],
    ]
    photos = tuple(tmp_path / f"{i}.png" for i in range(3))
    args = Namespace(interval=0, action_delay=0, publish_only=False)

    with pytest.raises(RuntimeError, match="Telegram did not return a single photo album"):
        await telegram_flood.run_cycle(client, "test_channel", "[load:test:1]", args, photos, asyncio.Lock())

    assert client.send_file.await_count == 2
    client.edit_message.assert_not_awaited()
    client.delete_messages.assert_not_awaited()


async def test_parallel_load_keeps_album_message_ids_adjacent(tmp_path):
    from itertools import count

    next_id = count(1)
    observed = []
    client = AsyncMock()

    async def send_message(*_args, **_kwargs):
        return SimpleNamespace(id=next(next_id))

    async def send_file(_target, media, **_kwargs):
        if isinstance(media, list):
            first = next(next_id)
            await asyncio.sleep(0)
            second = next(next_id)
            observed.append((first, second))
            return [album_photo(first, first), album_photo(second, first)]
        return SimpleNamespace(id=next(next_id))

    client.send_message.side_effect = send_message
    client.send_file.side_effect = send_file
    photos = tuple(tmp_path / f"{i}.png" for i in range(3))
    args = Namespace(interval=0, action_delay=0, publish_only=True)
    publication_lock = asyncio.Lock()

    await asyncio.gather(
        *(
            telegram_flood.run_cycle(client, "test", f"[load:test:{i}]", args, photos, publication_lock)
            for i in range(3)
        )
    )

    assert len(observed) == 3
    assert all(second == first + 1 for first, second in observed)
