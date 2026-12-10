import logging


class ChatsLocks:
    def __init__(self, name: str):
        self.__chats = {}
        self.__name = name

    def get(self, key):
        return MessagesLocks(self.__name, key, self.__chats)

    def __str__(self):
        return str(self.__chats)


class MessagesLocks:
    def __init__(self, name: str, chat_id, chats: dict):
        self.__name = name
        self.__chat_id = chat_id
        self.__chats = chats

    def add(self, value):
        logging.info(
            "Добавлена блокировка %s для чата %s %s",
            self.__name,
            self.__chat_id,
            value,
        )
        self.__chats.setdefault(self.__chat_id, set()).add(value)

    def remove(self, value):
        try:
            logging.info(
                "Снята блокировка %s для чата %s %s",
                self.__name,
                self.__chat_id,
                value,
            )
            chat = self.__chats[self.__chat_id]
            chat.remove(value)
            if not chat:
                del self.__chats[self.__chat_id]
        except KeyError:
            logging.warning(
                ("Не удалось снять блокировку %s для чата %s со значением %s. Текущие блокировки: %s"),
                self.__name,
                self.__chat_id,
                value,
                self.__chats.get(self.__chat_id, set()),
            )

    def contains(self, key) -> bool:
        return key in self.__chats.get(self.__chat_id, ())

    def __len__(self):
        return len(self.__chats.get(self.__chat_id, ()))

    def __str__(self):
        return str(self.__chats.get(self.__chat_id, set()))
