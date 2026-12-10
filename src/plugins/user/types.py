from enum import Enum


class Operation(Enum):
    NEW = "posted"
    EDIT = "edited"
    DELETE = "deleted"
