"""Single active storage provider; add SQL/NoSQL adapters in future releases."""
from .base_storage import BaseStorage
from .json_storage import JsonStorage


def open_storage(directory) -> BaseStorage:
    return JsonStorage(directory)
