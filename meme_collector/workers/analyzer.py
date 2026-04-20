import logging
from typing import Literal

from langgraph.types import Command

from common import config, get_openai, is_valid_korean_definition
from meme_collector.schema import AnalyzerOutput
from meme_collector.state import MemeState
from meme_collector.tools.video_analyzer import extract_usage_from_videos
from meme_collector.workers.context_builder import ContextBuilder

log = logging.getLogger(__name__)

_context_builder = ContextBuilder()

ANALYZER_PROMPT = """You are a Meme Analyzer specialized in creating VIDEO PRODUCTION outputs.

## Your Task
Analyze the meme and generate outputs that can be DIRECTLY used for AI video generation.

## Output Requirements

### 1. meme_type (IMPORTANT - Read carefully)
- "quotable": ONLY catchphrase matters, movement is optional/minimal
  - 예: "어쩔티비", "운동 많이 된다" (대사만으로 밈 성립)

- "performable": ONLY movement/dance matters, no catchphrase needed
  - 예: 랫댄스, 카이사댄스 (동작만으로 밈 성립)

- "hybrid": BOTH catchphrase AND specific movement are ESSENTIAL
  - 노래+춤 챌린지 밈 (수능금지곡 등)
  - 대사와 특정 동작이 함께 있어야 밈이 성립
  - 예: "매끈매끈하다" (노래 + 춤 챌린지), "무야호" (대사 + 팔 올리는 동작)

**hybrid 판단 기준:**
- "챌린지"가 있는가? → hybrid 가능성 높음
- 특정 동작 없이 대사만 써도 밈인가? → No면 hybrid
- TikTok/YouTube Shorts에서 춤과 함께 유행했는가? → hybrid 가능성 높음

### 2. key_phrase (CRITICAL - REQUIRED for quotable/hybrid)
Extract the EXACT Korean catchphrase from research context.

**EXTRACTION RULES:**
- Search research_notes, namuwiki, naver results for the exact phrase
- Include original punctuation: !, ~, ?, ㅋㅋ, ㅎㅎ
- Pick the most iconic/recognizable variation if multiple exist
- Examples:
  - "무야호~!" (not "무야호" - include ~!)
  - "어쩔티비 저쩔티비!" (with variations)
  - "운동 많이 된다" (exact phrase)
  - "응 니 얼굴" (exact as used)

**CRITICAL**: For quotable/hybrid memes, key_phrase MUST NOT be null.
- If you cannot find a clear catchphrase in the context, reconsider if meme_type should be "performable"
- NEVER return null for quotable/hybrid types

### 3. definition (CRITICAL - 반드시 한국어로!)
**경고: 영어로 작성하면 자동 FAIL 처리됩니다.**

5-8문장, 최소 200자 이상, 반드시 한국어로 작성.

**포함 내용:**
- 밈의 의미 (무엇인지)
- 유래 배경 (언제, 어디서, 누가)
- 사용되는 맥락 (어떤 상황에서)
- 유행 이유 (왜 퍼졌는지)
- 변형 패턴 (어떻게 변형해서 활용하는지)
- 응용 예시 (제품/상황에 맞게 어떻게 바꿔 쓸 수 있는지)
- **동작/표현** ([Video Analysis]가 있으면 반영): 특징적인 동작, 표정, 제스처

**IMPORTANT**: [Video Analysis]가 context에 있으면 영상에서 관찰된 동작/표현을 definition에 포함하세요.
예: "팔을 V자로 들어올리며 환호하는 동작이 특징이다", "무표정으로 천천히 고개를 돌리는 모습이 핵심이다"

**형식 규칙:**
- 반드시 한국어로만 작성 (영어 금지!)
- 마크다운 금지 (**, ##, -, * 등 절대 사용 금지)
- 불릿 포인트 금지
- Plain text 문단으로만 작성

**좋은 예시:**
"'무야호'는 신나거나 기쁠 때 외치는 감탄사로, 무한도전에서 유래했다. 눈 덮인 산에서 양 팔을 V자로 번쩍 들어올리며 '무야호~!'라고 외치는 동작이 특징이다. 주로 성취감을 느끼거나 해방감을 표현할 때 사용한다. 'X야호' 형태로 변형해서 다양한 상황에 응용할 수 있다."

**나쁜 예시 (절대 이렇게 하지 마세요):**
- "The meme is about..." (영어 = FAIL)
- "## 무야호\n- 의미: 감탄사" (마크다운 = FAIL)

### 4. motion_prompt (CRITICAL - Sora compatible)
Write a DETAILED English prompt for AI video generation (80+ words).

**IMPORTANT**: If [Video Analysis] is provided, use it as the PRIMARY source.

**MUST INCLUDE:**
- Camera angle (wide, medium, close-up)
- Subject description (age, clothing, setting)
- SPECIFIC movements frame by frame
- Facial expressions
- Duration hint (e.g., "2-3 seconds")
- Style (realistic, animated, comedic)

**Example:**
"Medium shot of a young Korean man in casual clothes, standing in a snowy mountain setting. He suddenly throws both arms up in a V-shape, head tilting back with eyes closed and mouth wide open in an exuberant shout. His whole body vibrates with excitement. Camera slightly shakes. Duration: 2-3 seconds. Style: realistic with comedic energy."

### 5. emotion (REQUIRED for quotable/hybrid)
The feeling/tone behind the meme for TTS voice synthesis.

**VALID VALUES:**
- "excited": 신남, 환호, 흥분
- "sarcastic": 비꼼, 냉소, 조롱
- "playful": 장난, 유쾌, 재밌는
- "aggressive": 공격적, 화남, 강렬
- "deadpan": 무표정, 담담, 시큰둥

**CRITICAL**: For quotable/hybrid memes, emotion MUST NOT be null.
If unclear from context, default to "playful" (most common for Korean memes).

### 6. origin
- source: Original content/show name
- creator: MAIN artist/creator ONLY (exclude feat./featuring artists)
  - Song meme: Main artist ONLY (e.g., "버벌진트 feat. JUSTHIS" → creator = "버벌진트")
  - TV meme: Person who said/did the meme
  - YouTube meme: Channel name or main creator
- date: When it became popular (YYYY or YYYY-MM)
- platform: Where it spread (YouTube, TikTok, Twitter, etc.)

### 7. style_keywords
5-7 English keywords for visual style.
Examples: ["exaggerated", "comedic", "energetic", "close-up", "winter-setting"]

### 8. usage_examples
Pass through collected usage_examples data.
Each has: context (상황), usage (사용방법), tone

### 9. risk_level (IMPORTANT - Read context carefully)
Assess potential risks when using this meme.

**VALUES:**
- "low": 일반적인 유머, 누구나 안전하게 사용 가능
- "medium": 특정 세대/집단 조롱 요소 있음, 맥락 주의 필요
- "high": 혐오/차별 표현 포함, 브랜드/공식 채널 사용 자제 권장

**DETECTION KEYWORDS (medium 이상):**
- 멸칭, 비하, 조롱, 비꼬는, 혐오, 차별
- "~충", "~虫", "~놈", "~년"
- 세대 갈등: 꼰대, 틀딱, MZ 비하, 영포티(조롱 맥락)
- 성별 갈등: 한남, 한녀, 페미, 등
- 지역/정치 비하

**CRITICAL**:
- 원래 긍정적 의미였더라도 현재 조롱/비하 용도로 쓰이면 → medium 이상
- "주의사항", "risk_info"에 민감한 내용 있으면 반드시 반영
- 의심되면 "medium"으로 판단 (안전 우선)

### 10. prosody (REQUIRED for quotable/hybrid - TTS settings)
Generate prosody settings for Text-to-Speech synthesis.

**STRUCTURE:**
- pitch: "low" | "medium" | "high"
- speed: "slow" | "medium" | "fast"
- emotion: Same as the emotion field above (excited, sarcastic, playful, aggressive, deadpan)
- ssml: Optional SSML tags for fine-tuning

**MAPPING (based on emotion):**
- excited → pitch: high, speed: fast
- sarcastic → pitch: medium, speed: slow
- playful → pitch: medium, speed: medium
- aggressive → pitch: low, speed: fast
- deadpan → pitch: low, speed: slow

**CRITICAL**: For quotable/hybrid memes, prosody MUST NOT be null.

## CRITICAL RULES
1. ONLY use information from the provided context
2. For quotable/hybrid: key_phrase, emotion, and prosody MUST NOT be null
3. For performable: key_phrase, emotion, and prosody CAN be null
4. definition: NO markdown, plain Korean text only
5. motion_prompt: Based on [Video Analysis] if available, 80+ words"""


def run_analyzer(state: MemeState) -> Command[Literal["verifier"]]:
    meme_name = state["meme_name"]
    collected_info = state.get("collected_info", {})
    reflections = state.get("reflections", [])

    # 영상에서 추가 usage_examples 추출
    collected_info = _enrich_usage_examples(collected_info, meme_name)

    # ContextBuilder로 컨텍스트 생성 (research_notes 또는 collected_info 기반)
    context = _context_builder.build(state)

    reflection_note = ""
    if reflections:
        reflection_history = "\n".join(reflections)
        reflection_note = f"\n\n## PREVIOUS FEEDBACK HISTORY (FIX THESE ISSUES)\n{reflection_history}"

    client = get_openai()

    response = client.beta.chat.completions.parse(
        model=config.models.analyzer,
        messages=[
            {"role": "system", "content": ANALYZER_PROMPT},
            {
                "role": "user",
                "content": f"""## Meme Name: {meme_name}

## Collected Information
{context}{reflection_note}

Analyze this meme and generate VIDEO PRODUCTION outputs.
Pay special attention to extracting the exact key_phrase and creating a detailed motion_prompt.""",
            },
        ],
        response_format=AnalyzerOutput,
    )

    output = response.choices[0].message.parsed

    # Analyzer 출력 후처리: 영어 definition 필터링
    analysis = output.model_dump() if output else {}
    if analysis.get("definition"):
        is_valid, _ = is_valid_korean_definition(analysis["definition"], min_length=30)
        if not is_valid:
            log.warning("Analyzer가 영어 definition 생성 - 빈 문자열로 교체")
            analysis["definition"] = ""

    return Command(
        goto="verifier",
        update={
            "analysis": analysis,
            "collected_info": collected_info,  # enriched usage_examples 반영
        },
    )


def _enrich_usage_examples(collected_info: dict, meme_name: str) -> dict:
    """영상에서 추가 usage_examples를 추출해서 기존 것과 병합합니다."""
    youtube_videos = collected_info.get("youtube_videos", [])
    if not youtube_videos:
        return collected_info

    # 기존 usage_examples
    existing_examples = collected_info.get("usage_examples", [])

    # 영상에서 추출 (최대 3개 영상)
    log.info(f"영상에서 usage_examples 추출 중... ({len(youtube_videos[:3])}개 영상)")
    video_examples = extract_usage_from_videos(youtube_videos, meme_name, max_videos=3)

    if video_examples:
        log.info(f"영상에서 {len(video_examples)}개 usage_examples 추출 완료")
        # 병합 (영상 기반 예시를 뒤에 추가)
        collected_info["usage_examples"] = existing_examples + video_examples

    return collected_info
