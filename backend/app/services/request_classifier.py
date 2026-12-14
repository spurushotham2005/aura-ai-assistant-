"""Intelligent Request Classification System for AURA AI."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Explicit source-code or text-markup requests that intentionally ask for code rather than a rendered raster image
_EXPLICIT_CODE_OR_TEXT_RE = re.compile(
    r"\b("
    r"python|javascript|typescript|react|jsx|tsx|java|c\+\+|c#|golang|rust|ruby|php|swift|kotlin|"
    r"html|css|sql|json|yaml|csv|xml|regex|powershell|bash|"
    r"code|source\s+code|snippet|function|class|method|script|program|app|website|webpage|component|"
    r"endpoint|api|database|schema|query|dockerfile|unit\s+test|tests|"
    r"svg\s+(?:code|markup|tag|path|string|file)|inline\s+svg|matplotlib|turtle|pillow|ascii\s+art|mermaid|"
    r"markdown|report|essay|article|blog|summary|outline|guide|tutorial|explanation|comparison|"
    r"plan|strategy|roadmap|schedule|todo|to-?do|task|checklist|list|email|letter|poem|story|joke|"
    r"equation|proof|formula|algorithm|table|spreadsheet|uml|erd|flowchart"
    r")\b",
    re.IGNORECASE,
)

# Direct visual-noun image generation requests (e.g., "create an image of ...", "show me a picture of ...", "sunset wallpaper")
_EXPLICIT_VISUAL_TRIGGER_RE = re.compile(
    r"(?:"
    r"\b(?:generate|create|draw|paint|sketch|render|illustrate|design|produce|visualize|visualise|make|show|give|craft|build|want|need)\s+"
    r"(?:(?:me\s+)?(?:an?\s+|some\s+)?)?"
    r"(?:(?:[a-z0-9\-]+\s+){0,4})?"
    r"(?:image|picture|pic|photo|photograph|illustration|artwork|art|painting|drawing|sketch|"
    r"wallpaper|poster|portrait|logo|emblem|icon|banner|thumbnail|scene|avatar|concept\s+art|digital\s+art)\b"
    r"|"
    r"\b(?:image|picture|pic|photo|photograph|illustration|artwork|painting|drawing|sketch|wallpaper|poster|portrait|avatar|logo)\s+(?:of|for|showing|featuring|with)\b"
    r"|"
    r"^(?:draw|paint|sketch|illustrate)\s+(?:an?\s+|me\s+(?:an?\s+)?)?.+$"
    r")",
    re.IGNORECASE,
)

# Generative scene verbs without explicit noun ("Generate a cute golden puppy playing in snow", "Imagine a cyberpunk tower")
_VISUAL_SCENE_GEN_RE = re.compile(
    r"^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:generate|create|make|render|imagine|visuali[sz]e)\s+"
    r"(?:(?:me\s+)?(?:an?\s+)?)?(?P<subject>.+)$",
    re.IGNORECASE,
)

_VISUAL_DESCRIPTOR_RE = re.compile(
    r"\b("
    r"galaxy|nebula|chakra|cosmos|universe|planets?|stars?|moon|sun|earth|astronaut|cyberpunk|futuristic|"
    r"landscape|sunset|sunrise|mountain|ocean|sea|beach|forest|jungle|river|lake|skyline|cityscape|city|village|temple|palace|castle|house|cabin|tower|"
    r"portrait|woman|man|girl|boy|warrior|samurai|knight|angel|queen|king|"
    r"dragon|cat|kitten|dog|puppy|wolf|lion|tiger|phoenix|bird|owl|eagle|butterfly|horse|whale|fox|panda|"
    r"car|bike|motorcycle|spaceship|rocket|train|ship|robot|mech|"
    r"crystal|lotus|rose|flower|tree|golden|silver|glowing|neon|bright|dark|blue|red|green|purple|pink|orange|violet|"
    r"cinematic|photorealistic|hyperrealistic|realistic|4k|8k|hd|watercolor|oil\s+painting|anime|manga|3d|pixel|surreal|dreamy|fantasy|sci[- ]?fi|aurora|"
    r"island|waterfall|volcano|rainforest|desert|snow|rain|night|cosmic|magical|mystical|abstract|minimalist|vintage|retro"
    r")\b",
    re.IGNORECASE,
)

# Requests that explicitly ask for source code output (so we never hijack genuine SVG/HTML coding questions)
_EXPLICIT_SOURCE_CODE_ASK_RE = re.compile(
    r"\b(in\s+(?:svg|html|css|python|javascript|react)|(?:svg|html|css|python|javascript|turtle|matplotlib|ascii)\s+code|"
    r"code\s+(?:for|to\s+draw|that\s+draws)|markup|snippet|tag|<svg)\b",
    re.IGNORECASE,
)

# Follow-up image edit / modification triggers (when conversation already has an image)
_IMAGE_MOD_RE = re.compile(
    r"\b("
    r"edit\s+(?:the\s+|this\s+)?image|modify\s+(?:the\s+|this\s+)?image|"
    r"change\s+(?:the\s+|this\s+)?(?:image|background|color|sky|lighting|style|chakra)|"
    r"make\s+(?:it|the\s+\w+)\s+(?:more\s+|less\s+)?(?:brighter|darker|gold|golden|vibrant|blue|purple|red|green|glowing|cinematic|realistic|larger|smaller|shorter|wider)|"
    r"add\s+(?:a|an|more|some|glowing|floating)?\s*\w+|"
    r"remove\s+(?:the|that)\s+\w+|replace\s+(?:the|with)\s+\w+|"
    r"regenerate|redesign|adjust\s+(?:the\s+)?(?:colors|brightness|style)|"
    r"same\s+image\s+(?:but|with)|variation\s+of"
    r")\b",
    re.IGNORECASE,
)

_IMAGE_ANALYZE_RE = re.compile(
    r"\b("
    r"what\s+is\s+(?:in\s+)?this|describe\s+(?:this|the)\s+image|analyze\s+(?:this|the)\s+image|"
    r"explain\s+(?:this|the)\s+(?:image|picture|photo|screenshot|diagram|chart)|"
    r"read\s+(?:this|the)\s+(?:text|image|screenshot)|extract\s+(?:all\s+)?text|ocr|what\s+color|who\s+is|"
    r"identify|inspect\s+(?:this|the)\s+image|summarize\s+(?:this|the)\s+(?:image|screenshot|document\s+image)"
    r")\b",
    re.IGNORECASE,
)

_CODE_RE = re.compile(
    r"(```|def\s+\w+|class\s+\w+|function\s+\w+|const\s+\w+|import\s+\w+|SELECT\s+.+\s+FROM|"
    r"\b(python|javascript|typescript|react|fastapi|node\.?js|java|c\+\+|sql|code|coding|program|"
    r"algorithm|debug|bug|error|exception|traceback|stack\s*trace|refactor|regex|"
    r"dockerfile|endpoint|api|compile|syntax|html|css|bash|powershell)\b)",
    re.IGNORECASE,
)

_MATH_RE = re.compile(
    r"(\b(calculus|derivative|integral|matrix|eigenvalue|probability|theorem|proof|solve\s+(?:for|the)|"
    r"equation|quadratic|polynomial|algebra|trigonometry|factorial|logarithm|differential|system\s+of\s+equations)\b|"
    r"[a-zA-Z]\s*[\^\*/\+\-=]\s*[\da-zA-Z\(].*?=|\^2|\^3)",
    re.IGNORECASE,
)

_LONG_REASONING_RE = re.compile(
    r"\b(explain\s+(?:in\s+detail|how|why)|in\s+detail|comprehensive|architecture|system\s+design|"
    r"trade-?offs?|step[- ]by[- ]step|analyze|analysis|deep\s+dive|compare|comparison)\b",
    re.IGNORECASE,
)

_RESEARCH_RE = re.compile(
    r"(https?://\S+|\b(latest|recent\s+developments?|news|today|current|search\s+(?:the\s+)?web)\b)",
    re.IGNORECASE,
)

_EXPLICIT_DIM_RE = re.compile(r"\b(\d{3,4})\s*[x×]\s*(\d{3,4})\b", re.IGNORECASE)


@dataclass(slots=True)
class RequestClassification:
    """Structured task classification emitted before execution."""

    category: str  # image_generation | image_edit | image_understanding | coding | complex_math | long_explanation | web_research | multilingual | fast_qa
    image_prompt: str = ""
    width: int = 1024
    height: int = 1024
    has_attached_image: bool = False
    has_prior_generated_image: bool = False
    reason: str = ""


def _extract_dimensions(text: str) -> tuple[int, int]:
    """Infer optimal output resolution & aspect ratio from natural language."""
    explicit = _EXPLICIT_DIM_RE.search(text or "")
    if explicit:
        w = max(256, min(1536, int(explicit.group(1))))
        h = max(256, min(1536, int(explicit.group(2))))
        return w, h

    lower = (text or "").lower()
    if re.search(r"\b(16\s*:\s*9|widescreen|ultrawide|wallpaper|banner|landscape|wide|cinematic)\b", lower):
        return 1280, 720
    if re.search(r"\b(9\s*:\s*16|portrait|vertical|mobile\s+wallpaper|phone\s+screen|story)\b", lower):
        return 768, 1024
    if re.search(r"\b(4\s*:\s*3)\b", lower):
        return 1024, 768
    if re.search(r"\b(3\s*:\s*4|poster)\b", lower):
        return 768, 1024
    return 1024, 1024


def _clean_image_prompt(raw: str) -> str:
    """Strip conversational command wrappers while preserving artistic detail."""
    cleaned = " ".join((raw or "").strip().split())
    cleaned = re.sub(
        r"^(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+|aura[,:]?\s+)*"
        r"(?:generate|create|draw|paint|sketch|render|illustrate|design|produce|make|show|give)\s+"
        r"(?:me\s+)?(?:an?\s+)?(?:image|picture|pic|photo|photograph|illustration|artwork|art|painting|drawing|render)?\s*(?:of\s+)?",
        "",
        cleaned,
        count=1,
        flags=re.IGNORECASE,
    ).strip()
    return cleaned or " ".join((raw or "").strip().split())


def classify_request(
    message: str,
    *,
    is_indian_language: bool = False,
    has_documents: bool = False,
    attached_images: list[dict[str, Any]] | None = None,
    has_prior_generated_image: bool = False,
    research_mode: str | None = None,
    explicit_agent: str = "auto",
) -> RequestClassification:
    """Classify user intent into a specialized routing category in <1ms."""
    raw = (message or "").strip()
    has_img_attachment = bool(attached_images)
    width, height = _extract_dimensions(raw)

    # 1. Explicit web research mode in ResearchHub (when no images attached)
    if (research_mode or "").strip().lower() in {"web_search", "deep", "webpage", "comparison"} or (
        explicit_agent == "research" and not has_img_attachment
    ):
        return RequestClassification(
            category="web_research",
            has_attached_image=has_img_attachment,
            has_prior_generated_image=has_prior_generated_image,
            reason="Live web research requested",
        )

    # 2. Attached image handling: ALWAYS analyze (or edit if explicitly asked) via Vision AI
    if has_img_attachment:
        if _IMAGE_MOD_RE.search(raw) and not _IMAGE_ANALYZE_RE.search(raw):
            return RequestClassification(
                category="image_edit",
                image_prompt=raw,
                width=width,
                height=height,
                has_attached_image=True,
                has_prior_generated_image=has_prior_generated_image,
                reason="Modify attached image",
            )
        return RequestClassification(
            category="image_understanding",
            image_prompt=raw or "Analyze this image in detail.",
            has_attached_image=True,
            has_prior_generated_image=has_prior_generated_image,
            reason="Analyze attached image with vision model",
        )

    # 3. Follow-up modification or inspection of a previously generated image in this chat
    if has_prior_generated_image:
        wants_fresh_image = bool(
            re.search(r"\b(new\s+image|brand\s+new|another\s+image|instead\s+generate)\b", raw, re.IGNORECASE)
        )
        if not wants_fresh_image and _IMAGE_MOD_RE.search(raw) and not _CODE_RE.search(raw):
            return RequestClassification(
                category="image_edit",
                image_prompt=raw,
                width=width,
                height=height,
                has_prior_generated_image=True,
                reason="Iterative image modification requested",
            )
        if _IMAGE_ANALYZE_RE.search(raw):
            return RequestClassification(
                category="image_understanding",
                image_prompt=raw,
                has_prior_generated_image=True,
                reason="Understand previously generated image",
            )

    # 4. Natural-language Image Generation detection (strictly guarded against source code requests)
    asks_for_code_output = bool(_EXPLICIT_SOURCE_CODE_ASK_RE.search(raw))
    has_non_image_object = bool(_EXPLICIT_CODE_OR_TEXT_RE.search(raw))
    explicit_img_gen = bool(_EXPLICIT_VISUAL_TRIGGER_RE.search(raw))
    scene_match = _VISUAL_SCENE_GEN_RE.match(raw)
    visual_subject_match = bool(scene_match and _VISUAL_DESCRIPTOR_RE.search(scene_match.group("subject")))

    if not asks_for_code_output and (
        explicit_img_gen or (visual_subject_match and not has_non_image_object)
    ):
        if not (explicit_img_gen and has_non_image_object and re.search(r"\b(diagram\s+of\s+(?:architecture|system|database|sql)|flowchart|uml|erd)\b", raw, re.I)):
            return RequestClassification(
                category="image_generation",
                image_prompt=_clean_image_prompt(raw),
                width=width,
                height=height,
                has_attached_image=False,
                has_prior_generated_image=has_prior_generated_image,
                reason="Automatic image generation detected",
            )

    # 5. Live web lookup / URL extraction
    if _RESEARCH_RE.search(raw) and not _CODE_RE.search(raw):
        return RequestClassification(
            category="web_research",
            reason="Live web lookup detected",
        )

    # 6. Programming / debugging / software engineering
    if explicit_agent == "coding" or _CODE_RE.search(raw):
        return RequestClassification(
            category="coding",
            reason="Programming or debugging task detected",
        )

    # 7. Complex mathematics / proofs / symbolic problem solving
    if _MATH_RE.search(raw):
        return RequestClassification(
            category="complex_math",
            reason="Mathematical or analytical reasoning detected",
        )

    # 8. Indic / Multilingual queries
    if is_indian_language:
        return RequestClassification(
            category="multilingual",
            reason="Multilingual / Indian-language conversation detected",
        )

    # 9. Long explanations, document deep dives, or multi-sentence architecture questions
    if has_documents or _LONG_REASONING_RE.search(raw) or len(raw.split()) >= 22:
        return RequestClassification(
            category="long_explanation",
            reason="Detailed explanation or deep reasoning detected",
        )

    # 10. Default -> Instant conversational model
    return RequestClassification(
        category="fast_qa",
        reason="Fast conversational request",
    )
