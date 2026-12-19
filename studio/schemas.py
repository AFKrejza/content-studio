"""Pydantic models the agents must return. The graph state stores them as plain dicts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Fact(BaseModel):
    statement: str
    source_id: str = Field(description="Id of the source, such as S1")
    quote: str = Field(description="Passage copied word for word from that source, without gaps")


class SourceFacts(BaseModel):
    """What the researcher notes about one source."""
    kind: Literal["independent", "commercial"]
    published: str = Field(description="Publication date as YYYY-MM-DD, YYYY-MM or YYYY; empty if unknown")
    facts: list[Fact]


class PlannedClaim(BaseModel):
    text: str
    source_ids: list[str]


class OutlineSection(BaseModel):
    heading: str = Field(description="Section heading; empty for the introduction")
    goal: str
    target_words: int
    claims: list[PlannedClaim]


class Outline(BaseModel):
    title_idea: str
    sections: list[OutlineSection]


class Evidence(BaseModel):
    source_id: str
    quote: str = Field(description="Passage copied word for word from that source, without gaps")


class ClaimCheck(BaseModel):
    section_id: str
    sentence: str = Field(description="The sentence copied from the draft, including its markers")
    claim: str
    source_ids: list[str] = Field(description="Sources the draft cites for this claim")
    verdict: Literal["supported", "partially_supported", "unsupported", "contradicted", "outdated"]
    evidence: list[Evidence]
    suggestion: str = Field(description="How to fix the claim; empty if it is supported")


class FactCheckReport(BaseModel):
    claims: list[ClaimCheck]


class EditedSection(BaseModel):
    id: str
    heading: str
    markdown: str


class EditedPost(BaseModel):
    sections: list[EditedSection]


class SeoData(BaseModel):
    title: str
    meta_description: str
    tags: list[str]
    keywords: list[str]
    slug: str
