from plugins.user.utils.chats_locks import ChatsLocks


def test_other_chats_do_not_evict_active_lock():
    locks = ChatsLocks("test")
    first = locks.get(1)
    first.add(42)
    for chat_id in range(2, 8):
        locks.get(chat_id).add(42)

    assert locks.get(1).contains(42)
    first.remove(42)
    assert not locks.get(1).contains(42)
    assert locks.get(2).contains(42)
