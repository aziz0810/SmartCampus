from dataclasses import dataclass


@dataclass(slots=True)
class ChatAPIError(Exception):
    status_code: int
    code: str
    message: str

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)
