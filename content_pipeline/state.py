from typing import Literal, TypedDict


class CharacterState(TypedDict, total=False):
    character_id: int
    character_name: str
    image_url: str
    image_prompt: str
    elevenlabs_voice_id: str
    voice_design_prompt: str


class SceneAsset(TypedDict, total=False):
    scene_key: str
    voice_gen_id: int
    audio_url: str
    duration_seconds: float
    image_id: int
    image_url: str
    scene_video_id: int
    video_url: str


class ContentPipelineState(TypedDict, total=False):
    # Input (ad_request)
    ad_id: int
    company_id: int
    item_name: str
    item_category: str
    item_keymessage: str
    item_images: list[str]
    item_url: str
    meme_id: int

    # Character
    character: CharacterState

    # Meme data (from DB)
    meme_name: str
    meme_definition: str
    meme_type: Literal["quotable", "performable"]
    key_phrase: str

    # Scenario output
    script_id: int
    title: str
    description: str
    scenes: list[dict]
    total_duration: float
    hashtags: list[str]

    # Scene assets (voice, image, video per scene)
    scene_assets: list[SceneAsset]

    # Final video
    video_id: int
    video_url: str
    thumbnail_url: str

    # Pipeline control
    phase: Literal[
        "init",
        "character",
        "scenario",
        "voice",
        "image",
        "scene_video",
        "compose",
        "done",
        "failed",
    ]
    status: Literal["pending", "running", "completed", "failed"]
    errors: list[str]
    total_cost: float


def get_initial_state(
    ad_id: int,
    company_id: int,
    item_name: str,
    item_category: str,
    item_keymessage: str,
    item_images: list[str],
    meme_id: int,
    item_url: str = None,
    character_id: int = None,
) -> ContentPipelineState:
    state: ContentPipelineState = {
        "ad_id": ad_id,
        "company_id": company_id,
        "item_name": item_name,
        "item_category": item_category,
        "item_keymessage": item_keymessage,
        "item_images": item_images or [],
        "meme_id": meme_id,
        "phase": "init",
        "status": "pending",
        "errors": [],
        "total_cost": 0.0,
        "scene_assets": [],
    }
    if item_url:
        state["item_url"] = item_url
    if character_id:
        state["character"] = {"character_id": character_id}
    return state
