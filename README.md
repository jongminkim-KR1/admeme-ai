# Admeme — AI 광고 영상 자동 생성 파이프라인

> **한국어 인터넷 밈을 활용해 제품 광고 숏폼을 자동 생성하는 멀티에이전트 시스템**
> SK Networks Family AI Camp 19기 Final 4팀 · 팀 프로젝트

---

## 📋 레포지토리 안내

이 레포는 팀 프로젝트의 **포트폴리오용 개인 사본**입니다.
- 원본은 팀 Organization에 비공개로 보관되어 있습니다
- 팀원 공동 작업이며, 본인(김종민) 기여 영역은 [아래 섹션](#-본인-기여-파트-김종민)에 명시했습니다
- 커밋 히스토리는 포트폴리오 목적으로 초기화되었으며, 원본 기여 이력은 팀 레포에 보존되어 있습니다

---

## 🎯 이 프로젝트가 해결하려는 문제

### 배경
숏폼 광고는 2022년 이후 광고 시장의 주력 포맷이 되었지만, 제작 사이클은 여전히 **기획 · 촬영 · 편집 · 더빙 · 후처리** 단계마다 사람이 붙는 구조입니다. 한편 밈 트렌드는 **생애주기가 짧고(평균 4~6주) 맥락 의존적**이라, 중소 브랜드가 유행하는 밈을 자사 광고에 활용하기까지 **타이밍을 놓치는 경우**가 많습니다.

### 기술적 난제
단순히 "LLM에 광고 시나리오 써줘"로 해결되지 않는 이유는 아래와 같았습니다.

1. **밈의 맥락 이해 부족** — 대부분의 밈은 한두 줄 텍스트만 봐서는 왜 웃긴지 알 수 없습니다. 유래, 사용 상황, 발화 톤까지 알아야 광고 카피에 자연스럽게 녹일 수 있습니다.
2. **데이터 분산** — 밈 정보는 나무위키, YouTube Shorts, 네이버 블로그, 커뮤니티에 흩어져 있고, 소스마다 신뢰도와 최신성이 다릅니다.
3. **LLM 환각** — 밈 이름을 넣으면 LLM이 그럴듯하게 지어내는 경우가 많아(예: 실존하지 않는 creator, 잘못된 유래), 검증 없이 생성물을 사용하면 광고 신뢰도가 훼손됩니다.
4. **생성 비용** — 밈 수집 · 시나리오 작성 · 이미지/영상 생성까지 모두 GPT-4o, Gemini, ElevenLabs 같은 고가 모델에 의존하면 광고 1건당 비용이 누적됩니다.
5. **영상 합성 품질** — 텍스트→이미지→영상까지 체인이 길어지는 동안 품질이 급격히 떨어지고, 실패를 늦게 발견하면 전체 파이프라인을 다시 돌려야 합니다.

---

## 🧩 해결 접근

### 1. 밈 이해를 위한 Deep Research 멀티에이전트 (`meme_collector/`)

단일 LLM 호출 대신, **각 정보원에 특화된 3명의 Researcher + 라우팅 Supervisor**로 분업시켰습니다.

```
                      Supervisor
                         │
         ┌───────────────┼───────────────┐
         ▼               ▼               ▼
    Text Researcher  Media Researcher  Usage Researcher
    (ReAct)          (ReAct)           (ReAct)
         │               │               │
         └───────┬───────┴───────────────┘
                 ▼
             Analyzer (Structured Output)
                 │
                 ▼
             Verifier (자기검증 · 100점 만점)
           │            │              │
          PASS         RETRY          FAIL
       (≥80점)     (60–79, 재조사)   (<60)
           │            │
           ▼            ▼
        Finalize     targeted retry
       (DB 저장)    (부족한 영역만 재조사)
```

- **Text Researcher**: 나무위키 · 네이버 블로그/뉴스를 ReAct 패턴으로 탐색해 `definition`, `origin`, `key_phrase` 수집
- **Media Researcher**: YouTube Shorts 검색 + Gemini Vision으로 영상 동작 분석 → `motion_prompt` 생성 (Sora 호환)
- **Usage Researcher**: 실제 블로그 · 영상 사례에서 "어떤 상황에서 어떻게 쓰는지" 추출
- **Analyzer**: 3인의 수집 결과를 Structured Output(Pydantic) 스키마로 정규화
- **Verifier**: 5개 항목(key_phrase · motion_prompt · definition · emotion · origin)을 점수화하여 PASS/RETRY/FAIL 판정 + **retry 시 어느 Researcher를 다시 돌릴지 타깃팅**

이 구조의 효과는 단순한 병렬화를 넘어서, "**검증 통과한 밈만 광고 파이프라인에 흘려보낸다**"는 품질 게이트 역할이었습니다.

### 2. 콘텐츠 생성 파이프라인 (`content_pipeline/`)

검증 통과한 밈을 바탕으로 **캐릭터 이미지 → 시나리오 → 씬별 이미지 → TTS → 영상 합성**을 수행합니다.

```
  광고 요청 (브랜드 · 상품 · 타깃 · 밈 ID)
           │
  ┌────────┴─────────┐
  │ 1단계 (병렬)      │  ← ThreadPoolExecutor로 동시 실행
  │  ├─ 캐릭터 이미지   │     (Gemini NanoBanana)
  │  └─ 음성 디자인     │     (ElevenLabs Voice Design)
  └────────┬─────────┘
           ▼
  2단계 — 시나리오 생성 (4개 씬)
           │
  ┌────────┴─────────┐
  │ LangGraph 생성 → 검수 → 조건부 재생성 루프 │
  └────────┬─────────┘
           ▼
  3단계 — 씬별 이미지 · TTS 동시 생성
           │
           ▼
  4단계 — ComfyUI 영상 생성 · ffmpeg 병합 · 자동 검수
           │  (Gemini Vision, 60점 미만 시 자동 재시도, 최대 3회)
           ▼
        최종 광고 영상
```

핵심 설계 결정:
- **Adapter 패턴 + Lazy Import**: Backend 서버가 AI 패키지 없이도 뜨게 하고, 실제 호출 시점에 AI 함수 로드. Mock · HTTP · Direct 3가지 모드 스위치 가능.
- **Asset / Content 2단계 분리**: 캐릭터/음성은 재사용되므로 먼저 확정하고, 시나리오/영상은 그 위에서 생성. 사용자가 캐릭터만 수정하고 싶을 때 전체 파이프라인을 다시 돌리지 않아도 됨.
- **검수 노드의 DB 저장**: 검수 결과를 새 테이블이 아닌 기존 `review_result` JSONB 컬럼에 `jsonb_set()`으로 저장. 스키마 변경 최소화.

### 3. 비용 절감: GPT-4o → 7B 모델 증류

시나리오 생성을 매번 GPT-4o로 호출하면 광고 1건당 비용이 누적됩니다. 이를 해결하기 위해 **Teacher–Student 증류 파이프라인**을 구성했습니다.

```
  [Teacher: GPT-4o]
       │  CoT + Scenario 학습 데이터 생성
       ▼
  데이터 큐레이션 (Pydantic 스키마 + 비즈니스 규칙 검증)
       │
  ┌────┴─────────────┐
  │ Train / Val / Test │  (Stratified 80 / 10 / 10)
  └────┬─────────────┘
       ▼
  [Student: SKT A.X 3.1 Light 7B]
       │  QLoRA + DoRA + NEFTune
       │  (HuggingFace Chat Template 자동 적용)
       ▼
  RunPod에서 학습 → 추론 서버 배포
```

**수치**:

| 항목 | 값 |
|---|---|
| 학습 데이터 생성량 | 2,379개 |
| 데이터 생성 성공률 | 99.96% |
| 데이터 생성 비용 | $49.96 |
| 밈 커버리지 | 119개 (전체 DB) |
| Split | Train 1,962 / Val 238 / Test 322 |

**기법 근거**:
- **QLoRA** — lora_dropout=0.1 (7-13B 권장, QLoRA 논문)
- **DoRA** — use_dora=true (ICML 2024, LLaMA 7B 기준 +3.7pp)
- **NEFTune** — alpha=5 (ICLR 2024, 학습 시 노이즈 주입)
- **Chat Template** — 모델별로 다른 템플릿을 `tokenizer.apply_chat_template()`로 자동 적용하여 하드코딩 제거

**모델 선정 근거**:
- Qwen 계열은 한국어 응답에 중국어 토큰이 섞이는 이슈 → 제외
- **SKT A.X 3.1 Light (7B, from-scratch)**: CLIcK 벤치마크 71.22점(한국 문화/상식 이해) 1위
- 2순위: Kakao Kanana 1.5 8B (Apache 2.0, 32K 컨텍스트)

### 4. 환각 억제: Structured Outputs + 자기검증

LLM이 정보를 지어내는 문제를 **프롬프트 설계 + 후처리 + Verifier**의 3중 방어로 억제했습니다.

- **System Prompt 원칙**: "절대 지어내지 마세요", 필드별 형식 규칙(key_phrase: 대사만, creator: 이름만) 명시
- **Ground Truth 예시 11개**: 프롬프트에 직접 삽입해 모델이 형식을 학습
- **규칙 기반 후처리**: `_clean_creator()`, `_clean_key_phrase()` — 문장 형태/설명문/괄호 필터링 (하드코딩 금지 원칙)
- **Verifier 점수**: 100점 만점 기준을 통과하지 못하면 finalize로 가지 못함

**개선 전후**:

| 지표 | 이전 | 이후 |
|---|---|---|
| creator 정확도 | ~30% | ~60–70% |
| key_phrase 정확도 | ~50% | ~70–80% |
| 전체 정확도 | ~40% | ~70% |
| YouTube 영상 검색 성공률 | 3% | 30%+ |

---

## 📊 주요 성과

| 영역 | 지표 |
|---|---|
| **밈 데이터베이스** | 119개 밈 수집 완료 (PROCESSED 120 / READY 12) |
| **Deep Research 품질** | 전체 정확도 40% → 70%, YouTube 검색 성공률 3% → 30%+ |
| **파인튜닝 데이터** | 2,379 샘플, 성공률 99.96%, 비용 $49.96 |
| **Content Pipeline** | 캐릭터·음성 병렬 생성, 시나리오 4씬 자동 생성, ComfyUI 영상 생성 + 자동 검수 (점수 < 60 재시도, 최대 3회) |
| **검수 자동화** | 이미지 GPT-5 Vision, 영상 Gemini — 통과 점수 미만 시 재생성 자동화 |
| **Production 안정성** | 상태 가드(409), FastAPI BackgroundTasks 비동기, 5분 폴링 타임아웃, step indicator 4단계 |
| **통합 테스트** | 10개 주요 케이스 (Scenario / Character / Voice / TTS / Scene Image / Full Sequence) 통과 |

---

## 🏗️ 기술 스택

| 구분 | 기술 |
|---|---|
| **LLM / Agent** | LangGraph 1.0, LangChain 1.2, OpenAI GPT-4o / GPT-5, Anthropic Claude, Google Gemini |
| **파인튜닝** | PEFT (QLoRA + DoRA + NEFTune), HuggingFace Transformers 5.0, Unsloth, RunPod |
| **Voice** | ElevenLabs Voice Design / TTS, OpenAI Whisper |
| **Vision** | Gemini Vision (영상 분석), GPT-5 Vision (이미지 검수) |
| **Video** | ComfyUI + LTX-2, ffmpeg (씬 병합 + crossfade) |
| **Data / Storage** | PostgreSQL, LangGraph Checkpoint (Postgres), S3 (boto3) |
| **Search** | YouTube Data API, Naver Search API, yt-dlp (fallback), BeautifulSoup (나무위키 크롤링) |
| **Python** | 3.11+, uv, ruff, pytest |

---

## 📁 레포 구조

```
admeme-ai/
├── meme_collector/              # Deep Research 멀티에이전트
│   ├── agent.py                 # MemeAgent 진입점
│   ├── graph.py                 # LangGraph StateGraph 컴파일
│   ├── schema.py                # Pydantic 출력 스키마 (MemeOutput 등)
│   ├── state.py                 # MemeState TypedDict
│   ├── deep_research/
│   │   ├── graph.py             # Supervisor + 3 Researcher + Analyzer + Verifier
│   │   ├── supervisor.py        # Command 기반 라우팅
│   │   └── researchers/
│   │       ├── text.py          # 텍스트 정보 수집 (ReAct)
│   │       ├── media.py         # 영상 검색/분석 (ReAct)
│   │       └── usage.py         # 사용 예시 추출 (ReAct)
│   ├── workers/
│   │   ├── analyzer.py          # Structured Output 분석
│   │   └── verifier.py          # 100점 만점 검증 + targeted retry
│   ├── tools/
│   │   ├── namuwiki.py          # 나무위키 크롤러
│   │   ├── naver_search.py      # 네이버 검색 API
│   │   ├── youtube.py           # YouTube + yt-dlp fallback
│   │   └── video_analyzer.py    # Gemini Vision
│   └── infra/
│       └── checkpointer.py      # PostgresSaver
│
├── content_pipeline/            # 광고 영상 생성 파이프라인
│   ├── pipeline.py              # run_asset/content_generation_step
│   ├── orchestrator.py          # 전체 흐름 오케스트레이션
│   ├── scenario/                # 시나리오 4씬 생성 + 검수 + 재생성
│   ├── voice/                   # ElevenLabs Voice Design / TTS
│   ├── image/                   # Gemini NanoBanana + GPT-5 Vision 검수
│   ├── video/                   # ComfyUI 영상 생성 + ffmpeg 병합 + Gemini 검수
│   └── db.py                    # DB I/O (검수 결과 JSONB 저장)
│
├── common/                      # 공통 모듈 (DB 등)
├── tests/                       # unit / integration / e2e / VLM
├── migrations/                  # DB 스키마 마이그레이션
├── scripts/                     # 파이프라인 실행 · 데이터 처리 스크립트
├── WORKLOG.md                   # 2주간 작업 기록 (80+ 섹션)
├── pyproject.toml
└── README.md
```

---

## 🚀 실행

### 설치
```bash
uv sync
```

### 환경 변수
```bash
OPENAI_API_KEY=...
ANTHROPIC_API_KEY=...
GOOGLE_API_KEY=...              # Gemini
ELEVENLABS_API_KEY=...
NAVER_CLIENT_ID=...
NAVER_CLIENT_SECRET=...
YOUTUBE_API_KEY=...
DATABASE_URL=postgresql://...
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
```

### 단일 밈 수집
```bash
uv run python -m meme_collector.agent --meme "매끈매끈하다"
```

### 통합 테스트
```bash
uv run pytest tests/integration/test_pipeline_steps.py -v
```

### 코드에서 사용
```python
from meme_collector.agent import MemeAgent
from content_pipeline.pipeline import run_asset_generation_step, run_content_generation_step

# 1. 밈 수집
agent = MemeAgent()
meme = agent.process("무야호")

# 2. 캐릭터 + 음성 병렬 생성
assets = run_asset_generation_step(character_style=..., voice_name=...)

# 3. 시나리오 → TTS → 영상 통합 생성
video = run_content_generation_step(
    ad_id=..., meme_id=meme.id, voice_id=assets["voice_id"], ...
)
```

---

## 👤 본인 기여 파트 (김종민)

팀 프로젝트이며, 본인은 **AI 파이프라인 설계/개발**을 담당했습니다. 구체적으로는:

### 1. Meme Collector Deep Research 파이프라인 설계
- LangGraph Supervisor + 3 Researcher + Analyzer + Verifier 구조 설계
- **Send API + Command(goto=[...])** 기반 Map-Reduce 패턴으로 Media · Usage Researcher 병렬화
- **ReAct 패턴**으로 각 Researcher가 자율적으로 Tool 선택 (namuwiki, naver, youtube, gemini vision)
- **Reflexion 패턴**: Verifier가 점수 기준 미달 시 `_determine_retry_target()`으로 부족한 영역 판단 후 해당 Researcher만 재실행

### 2. Structured Output 기반 자기검증 시스템
- 100점 만점 평가 항목(key_phrase 25 / motion_prompt 30 / definition 20 / emotion 10 / origin 15) 설계
- Pydantic 스키마(`MemeOutput`, `OriginInfo`, `UsageExample`, `Prosody`)로 환각 방지
- **System Prompt 원칙 + Ground Truth 11개 + 규칙 기반 후처리(`_clean_creator`, `_clean_key_phrase`)** 3중 방어
- 결과: creator 정확도 30% → 60–70%, key_phrase 정확도 50% → 70–80%

### 3. Teacher–Student 증류 파이프라인 (GPT-4o → 7B)
- 2,379개 CoT + Scenario 학습 데이터를 GPT-4o Teacher로 생성 (성공률 99.96%)
- **instruction 다양화** 스크립트로 오버피팅 방지
- **QLoRA + DoRA + NEFTune** 조합 및 HuggingFace `tokenizer.apply_chat_template()` 동적 적용 (모델별 ChatML/Llama3 차이 해소)
- **하이퍼파라미터 논문 기반 튜닝**: lora_dropout=0.1 (QLoRA), use_dora=true (ICML 2024), neftune_noise_alpha=5 (ICLR 2024)
- 한국어 모델 7개 벤치마크 비교 후 SKT A.X 3.1 Light 선정 (CLIcK 71.22점, from-scratch, 중국어 토큰 섞임 없음)

### 4. Adapter 패턴 + LangGraph Functional API 오케스트레이션
- Backend가 AI 패키지 의존성 없이도 기동하도록 **Lazy Import + 3-way Adapter(Direct / HTTP / Mock)** 구현
- `run_asset_generation_step()` — ThreadPoolExecutor로 캐릭터 이미지 + 음성 디자인 병렬 생성
- `run_content_generation_step()` — 시나리오 → TTS → 씬 이미지 → 영상 합성 통합 함수
- FastAPI `BackgroundTasks` 비동기 전환 + `GET /{ad_id}/status` 경량 폴링 엔드포인트 설계

### 5. 기타
- 이미지 검수 노드 Claude → **GPT-5 Vision** 교체 및 S3 presigned URL 처리
- 영상 검수 노드 **Gemini** 전환 (로컬 다운로드 후 `genai.upload_file`)
- JSON 파싱을 `split("```")` → **regex 기반 `parse_json_from_llm()`** 으로 교체하여 파싱 실패율 감소
- 검수 결과를 신규 테이블 없이 기존 `review_result` JSONB 컬럼에 `jsonb_set()` 저장 (스키마 변경 최소화)
- YouTube 검색 **yt-dlp fallback** 추가로 API 할당량 초과 시에도 검색 가능 (reference_videos 0 → 5)

---

## 👥 팀 · 출처

- **팀**: SK Networks Family AI Camp 19기 Final 4팀
- **원본 Organization**: https://github.com/SKN19-Final-4team (비공개)
- **관련 레포**
  - [admeme (monorepo)](https://github.com/jongminkim-KR1/admeme) — 배포용 통합 레포
  - [admeme-backend](https://github.com/jongminkim-KR1/admeme-backend) — FastAPI 백엔드
  - [admeme-frontend](https://github.com/jongminkim-KR1/admeme-frontend) — Next.js 프론트엔드

본 레포는 팀원 전원의 공동 저작물이며, 코드·문서의 권리는 팀원 전체에 귀속됩니다. 본인은 위에 명시된 파트를 담당했으며, 다른 팀원의 기여 영역(백엔드 API 설계, 프론트엔드 UX, 영상 합성 최적화 등)은 원본 조직 레포에 기록되어 있습니다.
