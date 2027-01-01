from dataclasses import dataclass

from pydantic import BaseModel

from ..llm import LLM


@dataclass(frozen=True)
class Agent[T: BaseModel]:
    """A role, its instructions and the type of answer it must give."""

    name: str
    phase: str
    job: str
    instructions: str
    output: type[T]

    def run(self, llm: LLM, **sections: str) -> T:
        return llm.ask(self.instructions, sections, self.output)
