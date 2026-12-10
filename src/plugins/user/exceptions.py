import logging

from plugins.user.types import Operation
from plugins.user.utils.chats_locks import MessagesLocks
from settings import APP_START_DATETIME


class UserBaseError(Exception):
    pass


class MessageBaseError(UserBaseError):
    stack_info = False
    exc_info = None
    logging_level = logging.INFO
    start_tmpl = "Source {source_id} {operation} message {message_id}"
    end_tmpl = ""
    include_message = False

    def __init__(self, operation: Operation, message, **kwargs):
        self.message = message
        self.operation = operation
        self.text = self.generate_exc_text(**kwargs)
        self.kwargs = kwargs
        logging.log(
            level=self.logging_level,
            msg=f"{self.__class__.__name__} : {self.text}",
            exc_info=self.exc_info,
            stack_info=self.stack_info,
        )

    def generate_exc_text(self, **kwargs):
        start_text = self.start_tmpl.format(
            source_id=self.message.chat_id,
            operation=self.operation.value,
            message_id=self.message.id,
        )

        text_items = [start_text]
        if end_text := self.end_tmpl.format(**kwargs):
            text_items.append(end_text)
        if self.include_message:
            text_items.append(f"message={self.message}")

        return f"{', '.join(text_items)}."

    def to_dict(self):
        return dict(
            name=self.__class__.__name__,
            level=logging.getLevelName(self.logging_level),
            text=self.text,
            operation=self.operation.name,
            kwargs=str(self.kwargs),
        )

    def __str__(self):
        return self.text


class MessageBlockedByMediaGroupError(MessageBaseError):
    """Сообщение было ранее заблокировано по message.grouped_id."""

    end_tmpl = "album {media_group_id} is already locked {blocked}"

    def __init__(self, operation: Operation, message, blocked: MessagesLocks):
        super().__init__(
            operation=operation,
            message=message,
            media_group_id=message.grouped_id,
            blocked=blocked,
        )


class MessageBlockedByIdError(MessageBaseError):
    """Сообщение было ранее заблокировано по message.id."""

    end_tmpl = "message is already locked {blocked}"

    def __init__(self, operation: Operation, message, blocked: MessagesLocks):
        super().__init__(operation=operation, message=message, blocked=blocked)


class MessageNotFoundOnHistoryError(MessageBaseError):
    """Сообщения нет в истории."""

    logging_level = logging.WARNING
    end_tmpl = "message is missing from history (date={date}, edit_date={edit_date})"

    def __init__(self, operation: Operation, message):
        if (
            message.date
            and message.edit_date
            and ((message.edit_date - message.date).total_seconds() < 10 or APP_START_DATETIME > message.date)
            or (not message.date and operation == Operation.DELETE)
        ):
            self.logging_level = logging.INFO

        if not message.date and operation != Operation.DELETE:
            self.include_message = True

        super().__init__(
            operation=operation,
            message=message,
            date=message.date,
            edit_date=message.edit_date,
        )


class MessageNotOnCategoryError(MessageBaseError):
    """Сообщение не публиковалось в категории."""

    end_tmpl = "message was never published to the category"


class MessageNotRewrittenError(MessageBaseError):
    """Сообщение нельзя отредактировать."""

    end_tmpl = "message cannot be edited in the category because it was forwarded"


class MessageNotModifiedError(MessageBaseError):
    """Сообщение не удалось перепечатать."""

    end_tmpl = "could not republish the message to the category ({error})"

    def __init__(self, operation: Operation, message, error: Exception):
        super().__init__(operation=operation, message=message, error=error)


class MessageRepeatedError(MessageBaseError):
    """Сообщение уже опубликовано в категории."""

    end_tmpl = "message is already published to the category"


class MessageFilteredError(MessageBaseError):
    """Сообщение не прошло фильтрацию."""

    end_tmpl = "message was filtered out"


class MessageMediaWithoutCaptionError(MessageBaseError):
    """Сообщение не может содержать подпись."""

    end_tmpl = "message cannot contain a caption"


class MessageIdInvalidError(MessageBaseError):
    """Случай когда почти одновременно приходит сообщение о редактировании и удалении сообщения из источника."""

    logging_level = logging.WARNING
    end_tmpl = "message operation failed ({error})"

    def __init__(self, operation: Operation, message, error: Exception):
        super().__init__(operation=operation, message=message, error=error)


class MessageForwardsRestrictedError(MessageBaseError):
    """Сообщение запрещено пересылать."""

    logging_level = logging.WARNING
    end_tmpl = "forwarding is restricted"


class MessageTooLongError(MessageBaseError):
    """Сообщение содержит слишком длинный текст."""

    logging_level = logging.ERROR
    end_tmpl = "republished message exceeds the character limit ({error})"

    def __init__(self, operation: Operation, message, error: Exception):
        super().__init__(operation=operation, message=message, error=error)


class MessageBadRequestError(MessageBaseError):
    """Сообщение привело к необработанной ошибке при запросе."""

    logging_level = logging.ERROR
    end_tmpl = "Telegram request failed ({error})"

    def __init__(self, operation: Operation, message, error: Exception):
        super().__init__(operation=operation, message=message, error=error)


class MessageUnknownError(MessageBaseError):
    """Сообщение привело к неизвестной ошибке."""

    logging_level = logging.ERROR
    end_tmpl = "unexpected error ({error})"

    def __init__(self, operation: Operation, message, error: Exception):
        super().__init__(operation=operation, message=message, error=error)


class MessageCleanedFullyError(MessageBaseError):
    """Сообщение при очистке осталось без текста."""

    end_tmpl = "cleanup removed all text and the message will be skipped"
