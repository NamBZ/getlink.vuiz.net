from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

FormatId = Annotated[str, Field(pattern=r"^(mp4-[0-9]{1,5}(-wm)?|mp3-(original|128|192|256|320)|gif)$")]
Identifier = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


@dataclass(frozen=True)
class Provider:
    key: str
    service: str
    hosts: tuple[str, ...]
    path: str


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Extract(Input):
    url: str = Field(min_length=1, max_length=4096)


class Job(Input):
    extract_id: Identifier


class Download(Job):
    action: Literal["download"]
    format_id: FormatId


class Convert(Job):
    action: Literal["convert"]
    output: Literal["mp3"]
    bitrate: Literal[128, 192, 256, 320] = 192


JobRequest = Annotated[Download | Convert, Field(discriminator="action")]


class MediaError(Exception):
    """Short, public error codes only."""
