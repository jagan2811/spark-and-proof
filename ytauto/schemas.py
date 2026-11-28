"""Structured-output schemas the LLM must return. Keep them flat and simple."""
from __future__ import annotations

from pydantic.json_schema import SkipJsonSchema
from pydantic import BaseModel


class IdeaProposal(BaseModel):
    pillar: str
    working_title: str
    premise: str
    why_it_will_perform: str
    thumbnail_concept: str
    signal_video_ids: list[str]     # research videos this idea is grounded in
    central_question: str = ""      # the one question the video answers; decides the primary pillar
    storytelling_opportunity: str = ""   # the mystery, investigation and turning point
    discovery_signal: str = ""      # scientific | engineering | curiosity | emerging_technology
    secondary_tags: list[str] = []  # other pillars it touches, for search and analytics only (never counted)
    pillar_reason: str = ""


class TopicCriterion(BaseModel):
    criterion: str
    score: int          # 0-10
    reason: str
    evidence: str       # what supports the score: signal ids, named studies or sources; "none" if nothing does


class TopicEvaluation(BaseModel):
    idea: int           # index in the list given
    scores: list[TopicCriterion]
    research_found: str  # the credible research behind the idea, or "none found"


class TopicEvaluations(BaseModel):
    evaluations: list[TopicEvaluation]


class IdeaSlate(BaseModel):
    ideas: list[IdeaProposal]


class ScriptLine(BaseModel):
    # Permanent id, set by code (script.ensure_ids / carry_ids), never by the model: files kept per line (Flow clips,
    # cards, passed footage) follow it when lines are cut or moved. Hidden from the schema the model answers in.
    id: SkipJsonSchema[str] = ""
    narration: str
    visual: str             # stock-search query or image prompt for this line
    on_screen_text: str     # empty string when none
    pace: str = "normal"    # delivery: "slow" (reveals, key numbers, weight) | "normal" | "fast" (build-up, lists)
    pause_after: float = 0.3   # seconds of silence after the line: a beat before a reveal, after a question


class Pronunciation(BaseModel):
    term: str        # as written in the narration ("Iwatani")
    say: str         # how the narrator should say it ("ee-wah-TAH-nee")


class ScriptSection(BaseModel):
    heading: str
    lines: list[ScriptLine]


class Script(BaseModel):
    title: str
    thumbnail_text: str
    sections: list[ScriptSection]   # sections[0] is the hook
    sources: list[str]
    pronunciations: list[Pronunciation] = []   # hard names for the narrator; narration keeps the real spelling

    def narration(self) -> str:
        return " ".join(line.narration for s in self.sections for line in s.lines)

    def lines(self) -> list[ScriptLine]:
        return [line for s in self.sections for line in s.lines]


class CriterionScore(BaseModel):
    criterion: str
    score: int              # 0-10
    weakest_line: str       # quoted from the script
    fix: str                # a specific, actionable rewrite instruction
    reason: str = ""        # the evidence behind the score, naming lines


class ScoreCard(BaseModel):
    scores: list[CriterionScore]
    summary: str


class VideoMetadata(BaseModel):
    titles: list[str]           # 5 candidates, best first
    description: str            # first two lines carry the hook; chapters are added in code
    tags: list[str]
    thumbnail_texts: list[str]  # 3 variants, 3-5 words each
    thumbnail_query: str = ""   # stock photo search for the thumbnail background, e.g. "Burj Khalifa"
    pinned_comment: str = ""    # for you to post and pin: ends in one specific question viewers can argue about


class Claim(BaseModel):
    id: int
    text: str
    source: str     # publication, title, URL; never invented
    status: str     # supported | uncertain | needs_human
    note: str = ""  # why uncertain, contradictions, possible staleness
    evidence_level: str = ""   # one of niche.EVIDENCE_LEVELS
    source_type: str = ""      # one of niche.SOURCE_TYPES (preprint included)
    source_title: str = ""
    author: str = ""           # author or organization
    published: str = ""        # publication date as given, "unknown" if not
    passage: str = ""          # the supporting passage or where in the source it is
    limitations: str = ""


class Concept(BaseModel):
    name: str
    summary: str
    why: str
    curiosity: int
    emotion: int
    originality: int
    progression: int
    relevance: int
    evidence: int


class Hook(BaseModel):
    text: str
    why: str
    curiosity: int
    clarity: int
    originality: int
    relevance: int


class Beat(BaseModel):
    heading: str
    purpose: str            # hook | mystery | background | escalation | evidence | reveal | conclusion
    summary: str
    claim_ids: list[int]
    open_loop: str = ""
    payoff: str = ""


class ResearchSource(BaseModel):
    """One source found on the web for a video, with words copied exactly from it."""
    id: int
    url: str
    title: str
    publisher: str           # publication, agency, journal or site
    author: str              # person or organization; "" if not given
    published: str           # date as the page gives it, or "unknown"
    source_type: str         # one of niche.SOURCE_TYPES
    excerpts: list[str]      # up to 3 passages copied word for word from the page, each 40 words or fewer


class ResearchFinding(BaseModel):
    """Something the video could say, and which sources back it."""
    claim: str
    source_ids: list[int]
    evidence_level: str      # one of niche.EVIDENCE_LEVELS
    note: str                # disagreement between sources, limits, or "" if none


class ResearchDossier(BaseModel):
    summary: str
    sources: list[ResearchSource]
    findings: list[ResearchFinding]
    gaps: list[str]          # what the video needs that no reliable source was found for


class Brief(BaseModel):
    claims: list[Claim]
    concepts: list[Concept]
    chosen_concept: int
    hooks: list[Hook]
    chosen_hook: int
    outline: list[Beat]
    recommendation: str


CLAIM_STATUSES = ("VERIFIED", "PARTIALLY_VERIFIED", "UNSUPPORTED", "CONTRADICTED", "NEEDS_HUMAN_REVIEW")


class VerifiedClaim(BaseModel):
    """One factual statement in the script, title or thumbnail, mapped to the evidence that backs it (or doesn't)."""
    id: int
    where: str          # "line 12", "line 12 on-screen", "title" or "thumbnail"
    line: int           # script line number; -1 for the title and thumbnail
    claim: str
    source_url: str     # the URL or source named in the evidence; empty when there is none
    source_date: str    # publication date from the evidence, "unknown" when not given
    excerpt: str        # the words of the evidence that support or contradict it; empty when there are none
    status: str         # one of CLAIM_STATUSES
    confidence: str     # high | medium | low
    critical: bool      # the story depends on it, or it is a statistic, record or headline fact
    problem: str        # "" or: unsupported statistic | exaggerated | outdated | wrong source | contradicted
    fix: str            # a rewrite that stays within the evidence; "" when VERIFIED
    evidence_level: str = ""   # how strong the evidence is (niche.EVIDENCE_LEVELS)
    wording_ok: bool = True    # the line's certainty matches the evidence level ("An early study found", not "Scientists proved")


class ClaimVerification(BaseModel):
    claims: list[VerifiedClaim]


class JudgedCriterion(BaseModel):
    """One rubric criterion after every judge run: the mean, how far the runs disagreed, and one consolidated fix."""
    criterion: str
    score: float             # mean of the runs, 0-10
    runs: list[int]          # each run's score
    spread: int              # highest minus lowest
    stdev: float
    disputed: bool           # spread at or over scoring.disagreement
    weakest_line: str
    fix: str
    reason: str
    common_weakness: bool    # two or more runs quoted the same weakest line


class Judgement(BaseModel):
    scores: list[JudgedCriterion]
    summary: str
    runs: int
    disputed: list[str]
    failure: str = ""        # set when the evaluation failed: nothing may pass on it


class Segment(BaseModel):
    """15-30 seconds of the script as a viewer meets it, scored 0-10 on each retention signal."""
    start_line: int
    end_line: int
    curiosity: int           # a question or gap is building
    new_information: int
    surprise: int
    emotion: int
    pattern_interrupt: int   # a change of pace, angle, voice or visual
    progression: int         # the story moves forward
    density: int             # 10 = every sentence earns its place; low = padding or overload
    visual: int              # what can be shown, not just said
    unresolved: list[str]    # questions open at the end of the segment
    payoff: str              # what the viewer gets here; "" if nothing
    risk: str                # low | medium | high: how likely viewers leave here
    problems: list[str]      # boring, repetitive, unnecessary, too dense, unanswered question ...
    fix: str                 # a concrete rewrite; "" when risk is low


class SectionRewrites(BaseModel):
    sections: list[ScriptSection]


class SectionRewrites(BaseModel):
    sections: list[ScriptSection]


class CuriosityCheck(BaseModel):
    question: str
    ok: bool
    fix: str    # what to change, empty if ok


class CuriosityReview(BaseModel):
    checks: list[CuriosityCheck]
    unpaid_loops: list[str]      # questions or promises the script never answers
    flat_stretches: list[str]    # over 30 seconds with nothing new: time range, lines, what to add


class RetentionAudit(CuriosityReview):
    segments: list[Segment]      # one per segment given in the prompt, in order


class PackagingScore(BaseModel):
    dimension: str
    score: int       # 0-10
    note: str


class PackagingReview(BaseModel):
    title: list[PackagingScore]
    thumbnail: list[PackagingScore]
    complement: bool          # title and thumbnail carry one idea between them without repeating each other
    complement_note: str
    misleading: bool          # either promises something the script doesn't deliver
    misleading_note: str
    better_title: str         # "" when the title is fine
    better_thumbnail_text: str   # "" when the thumbnail text is fine


class ShortPlan(BaseModel):
    start_line: int
    end_line: int
    title: str


class SearchPhrases(BaseModel):
    queries: list[str]


class HashtagPlan(BaseModel):
    long: list[str]     # for the full video, without '#'
    short: list[str]    # for the Short


class GraphicSpec(BaseModel):
    line: int = 0           # the script line it plays under
    kind: str               # equation | scale | counter | chain | compare | statement
    title: str = ""
    items: list[str] = []
    highlight: str = ""


class Graphics(BaseModel):
    graphics: list[GraphicSpec]
    symbol: str = ""        # the thumbnail's visual hook, for an abstract subject


class StockSearch(BaseModel):
    visual: str   # the script's visual note, copied
    query: str    # 1-3 concrete, filmable words, as stock libraries tag clips
    alt: str      # a broader second try for the same subject
    must: str     # the subject word a result's tags must contain
    extra: list[str] = []   # more searches, added by the rescue pass when the first two find nothing usable


class StockSearchPlan(BaseModel):
    searches: list[StockSearch]
    broll: list[str] = []   # general footage of the video's subject and setting, usable under almost any line


class StockRescue(BaseModel):
    visual: str          # the visual note, copied
    queries: list[str]   # 3 different concrete searches (another angle, a related object, a fitting metaphor)


class StockRescues(BaseModel):
    rescues: list[StockRescue]


class ClipReview(BaseModel):
    visual: str        # the visual note, copied
    keep: list[int]    # numbers of the candidates whose tags fit it


class ClipReviews(BaseModel):
    reviews: list[ClipReview]


class LabelStyle(BaseModel):
    label: str       # the on-screen text, copied
    icon: str        # a Material Icons name, e.g. "shower"
    highlight: str   # the part of the label shown in the accent colour, copied exactly


class LabelStyles(BaseModel):
    styles: list[LabelStyle]


class VisualFix(BaseModel):
    line: int        # the line number shown in the prompt
    visual: str      # the new visual note: 3-6 words a stock library can show


class VisualFixes(BaseModel):
    fixes: list[VisualFix]


class CandidateIssue(BaseModel):
    code: str        # the tile's code on the sheet, e.g. "12.3"
    problem: str     # off_topic | cutout | illustration | people | animal | text | weak | other
    detail: str


class CandidateReview(BaseModel):
    rejects: list[CandidateIssue]   # only candidates that should not be used


class ShotIssue(BaseModel):
    shot: int        # the #number on the contact sheet
    problem: str     # off_topic | cutout | illustration | people | animal | text | label | other
    detail: str      # what is wrong, in a few words


class FrameReview(BaseModel):
    issues: list[ShotIssue]   # only shots with a problem


class ThumbIssue(BaseModel):
    thumb: int       # 1-based
    problem: str


class ThumbReview(BaseModel):
    issues: list[ThumbIssue]


class ItemVerdict(BaseModel):
    id: str          # the checklist item's id, e.g. "C3"
    verdict: str     # pass | fail | na (not applicable to this video)
    reason: str      # the evidence, in a sentence
    fix: str         # for a fail: what to change, specifically; else ""


class ViralityReview(BaseModel):
    items: list[ItemVerdict]
    summary: str


class Lessons(BaseModel):
    lessons: list[str]   # 2-5 specific lessons for future scripts, hooks, narration, editing or thumbnails



class ThumbScore(BaseModel):
    criterion: str     # one of niche packaging.thumbnail.scoring
    score: int         # 0-10
    reason: str


class ThumbConcept(BaseModel):
    """One thumbnail idea, planned from the whole script before any image is made."""
    approach: str          # mystery | unexpected | scale | hidden_world | consequence | other
    central_idea: str
    subject: str
    background: str
    camera: str            # angle and composition
    lighting: str          # lighting and colour palette
    trigger: str           # the emotional or intellectual pull
    text: str              # 0-4 words, "" when the image says it alone
    why_click: str
    title_synergy: str     # how it and the title make one question without repeating each other
    supported_by_lines: list[int]   # script lines that show the video delivers what it promises
    misleading: bool       # true if it promises or shows something the video doesn't deliver
    accuracy_note: str
    scores: list[ThumbScore]
    image_prompt: str      # for Nano Banana Pro / an image model: no text in the image (text is added in code)
    negative_prompt: str
    ab_hypothesis: str     # what this variation tests, if picked for an A/B test
    ab_variable: str       # the one visual variable it changes


class ThumbPlan(BaseModel):
    curiosity: str             # the video's central curiosity, in two sentences
    strongest_reveal: str      # the most surprising, visual moment in the story, with its line numbers
    concepts: list[ThumbConcept]


class TitleAnalysis(BaseModel):
    central_topic: str
    audience_question: str
    surprising_discovery: str
    curiosity_angle: str        # the strongest reason to click, which may not be the most important fact
    misconception: str          # the belief the video challenges, "" if none
    payoff: str                 # the final reveal
    primary_keyword: str


class TitleCandidate(BaseModel):
    title: str
    strategy: str               # curiosity | mystery | unexpected | how_it_works | consequence | counterintuitive
    trigger: str                # the psychological pull
    scores: list[ThumbScore]    # one per niche packaging.title.scoring criterion, 0-10 with a reason
    weakness: str               # its main weakness, even for strong titles
    improved: str               # a better version when one exists, else ""
    supported_by_lines: list[int]
    misleading: bool
    accuracy_note: str
    thumbnail_idea: str         # a picture that would complement it without repeating it


class TitlePlan(BaseModel):
    analysis: TitleAnalysis
    candidates: list[TitleCandidate]
    secondary_keywords: list[str]
    search_phrases: list[str]   # 3 phrases people type, for checking the competition
    opening_sentence: str       # a natural first line for the description



# ---------------------------------------------------------------- script-aware visuals (stages/visual_plan.py)

class VideoContext(BaseModel):
    """What the whole video is about, so a single sentence is never read on its own."""
    topic: str
    central_question: str
    main_subject: str
    domain: str                    # e.g. "AI research", "deep-sea biology", "structural engineering"
    entities: list[str]            # people, institutions, papers, products, species, missions named in the script
    objects: list[str]             # real things that can be shown: instruments, hardware, documents, places
    mechanisms: list[str]          # the processes the video explains
    locations: list[str]
    visual_world: str              # the environments that belong in this video (one or two sentences)
    off_limits: list[str]          # stock tropes that would mislead here (e.g. mountains for an AI paper)
    # The main subject described physically for a video model that may not know it by name (shape, size, material,
    # colour, distinctive features), or "" for everyday subjects. Every prompt about it carries the same description,
    # so a rare object ("a Roman dodecahedron") is never left to the model's guess (it drew gaming dice).
    appearance: str = ""


class SceneCard(BaseModel):
    """The plan for one line's AI clip. Code assembles the prompt from these fields, subject first."""
    line: int
    scene_purpose: str             # what this moment does in the story
    main_subject: str              # the real subject of THIS line, from the narration and the video context
    action: str                    # what the subject is doing, visibly
    visual_type: str               # literal | explanatory | metaphorical
    metaphor_from_script: str      # metaphorical only: the narration's own words that make the metaphor; else ""
    environment: str
    required_elements: list[str]
    forbidden_elements: list[str]
    camera: str                    # one slow move
    method: str                    # flow | graphic: a diagram card would explain it better than video (read by code)
    # The video's main subject itself is in frame (so its fixed appearance goes into the prompt). Stated by the planner:
    # matching words wrongly gave a shot of "Roman clay roof tile" the dodecahedron's description (video #10, line 63).
    shows_main_subject: bool
    # Where the light comes from and how the subject is lit, so it is clearly visible. "" on cards planned before
    # 2026-11-28 (their prompts carry only the channel style's lighting).
    lighting: str = ""


class SceneCards(BaseModel):
    cards: list[SceneCard]


class PromptCheck(BaseModel):
    """Gate 1, from a reviewer that did not write the prompt."""
    line: int
    subject_match: int             # 0-10: does the prompt show the subject the narration is about?
    action_match: int
    context_match: int             # does it belong in this video and next to its neighbouring scenes?
    scientific_accuracy: int
    visual_clarity: int
    overall_relevance: int         # 0-100
    # Can a text-to-video model render this faithfully in one 8-second shot? Low for a rare object named but not
    # described, exact counts, sizes or comparisons it must get right, an absence to show, or readable text.
    renderable: int                # 0-10
    # Would a viewer get THIS line's point from the clip alone? Low for claims, records, numbers or reasoning that no
    # picture shows ("the records were never published"): those belong on an explainer card, not in a Flow clip.
    point_visible: int             # 0-10
    # Will the subject be clearly lit and easy to see? Low for night, deep-sea or dark scenes with no light on the
    # subject, silhouettes, heavy shadow, "barely visible" (video #12: the darkest clips were near-silhouettes).
    visibility: int                # 0-10
    unrelated_elements: list[str]
    misleading_elements: list[str]
    reason: str


class PromptChecks(BaseModel):
    checks: list[PromptCheck]


class ClipCheck(BaseModel):
    """Gate 2: the clip that was actually made, from frames across its whole length."""
    subject_visible: int           # 0-10
    action_visible: int
    elements_present: int
    matches_narration: int
    coherent: int                  # no glitches, melting objects, garbled shapes, black blocks
    overall_relevance: int         # 0-100
    unrelated_elements: list[str]  # notes: props or details the scene didn't ask for (shown, never a rejection alone)
    misleading_elements: list[str]  # notes: imperfections a careful viewer might notice (shown, never a rejection alone)
    defects: list[str]
    # Only what makes the clip wrong for this line: a different subject, something the narration contradicts, or a
    # false impression a viewer would take away. A clip is rejected for these, never for the notes above.
    blocking_problems: list[str]
    reason: str
