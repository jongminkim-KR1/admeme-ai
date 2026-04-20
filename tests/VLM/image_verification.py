import base64
import mimetypes
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI


def _build_image_input(image_ref: str) -> dict:
    if image_ref.startswith(("http://", "https://")):
        return {"type": "input_image", "image_url": image_ref}

    path = Path(image_ref)
    if not path.exists():
        raise FileNotFoundError(f"Image path not found: {image_ref}")

    mime, _ = mimetypes.guess_type(path.name)
    if mime not in {"image/jpeg", "image/png", "image/gif", "image/webp"}:
        raise ValueError(f"Unsupported image type: {mime}")

    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"type": "input_image", "image_url": f"data:{mime};base64,{data}"}


def score_image(
    image_ref: str,
    criteria: str,
) -> dict:
    if not image_ref:
        return {"status": "failed", "error": "image_url or image_path is required"}
    if not criteria:
        return {"status": "failed", "error": "criteria is required"}

    repo_root = Path(__file__).resolve().parents[2]
    load_dotenv(dotenv_path=repo_root / ".env")
    client = OpenAI()

    prompt = f"""
다음 이미지를 기준에 따라 엄격하게 평가해주세요.

평가 기준:
{criteria}

채점 규칙:
- 핵심 속성(색상/종/포즈/스타일/분위기/배경 등)이 어긋나면 큰 감점
- 색상 불일치: 최소 30점 이상 감점
- 핵심 속성 2개 이상 불일치: 50점 이하로 제한
- 완전 일치가 아닌 경우 90점 이상 금지

응답 형식 (JSON):
{{"score": 0-100 정수, "summary": "간단 이유"}}
"""

    response = client.responses.create(
        model="gpt-5",
        max_output_tokens=512,
        reasoning={"effort": "low"},
        text={"format": {"type": "json_object"}},
        input=[
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": prompt + "\n\nJSON만 출력하세요."},
                    _build_image_input(image_ref),
                ],
            }
        ],
    )

    output_text = response.output_text or ""
    if not output_text:
        parts = []
        for item in response.output or []:
            if getattr(item, "type", None) == "message":
                for c in getattr(item, "content", []) or []:
                    ctype = getattr(c, "type", None)
                    if ctype in ("output_text", "text"):
                        parts.append(getattr(c, "text", ""))
        output_text = "\n".join(p for p in parts if p)

    return {"status": "ok", "output_text": output_text, "raw_output": response.output}


if __name__ == "__main__":
    repo_root = Path(__file__).resolve().parents[2]
    load_dotenv(dotenv_path=repo_root / ".env")
    test_image_url = "https://png.pngtree.com/png-clipart/20250130/original/pngtree-cute-blue-cat-character-design-png-image_20351134.png"
    test_criteria = (
        "정면을 보지 말고, 약간 측면을 보면서 소비자를 유혹하는 표정을 지어줘. 눈은 더 초롱초롱하게 만들고, 입 모양은 'ㅅ' 모양으로 귀엽게 강조해줘."
    )
    result = score_image(test_image_url, test_criteria)
    if result["output_text"]:
        print(result["output_text"])
    else:
        print("[no output_text] raw_output:", result.get("raw_output"))
