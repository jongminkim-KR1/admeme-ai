"""
시나리오 생성 에이전트 실행
"""
from dotenv import load_dotenv
from typing import List
from content_pipeline.scenario.scenario_graph import create_scenario_graph
from content_pipeline.scenario.scenario_state import ScenarioState


def run_scenario_agent(
        ad_id: int, 
        generate_template: str,
        review_template: str,
        regenerate_template: str,
        meme_example_template: str,
        used_templates: List[str]
    ) -> ScenarioState:
    """
    시나리오 생성 에이전트 실행
    
    Args:
        ad_id: 광고 ID (company 테이블)
        meme_id: 밈 ID
        
    Returns:
        최종 State (script_id 포함)
    """
    # 환경 변수 로드
    load_dotenv()
    
    # 초기 State 생성
    initial_state: ScenarioState = {
    "ad_id": ad_id,
    "meme_id": None,
    "company_data": None,
    "meme_data": None,
    "scenario": None,
    "generation_type": "initial",
    "review_result": None,  
    "retry_count": 0,  
    "human_retry_count": 0,
    "script_id": None,
    "generate_template": generate_template,
    "review_template": review_template,
    "regenerate_template": regenerate_template,
    "meme_example_template": meme_example_template,
    "used_templates": used_templates,
    "error": None,
    "status": "running"
    }
    
    # 그래프 생성
    graph = create_scenario_graph()
    
    # 실행
    result = graph.invoke(initial_state)
    
    return result


if __name__ == "__main__":
    from content_pipeline.scenario.prompts.generate_scenario_templates import GENERATE_SCENARIO_TEMPLATE_V2
    from content_pipeline.scenario.prompts.review_scenario_templates import REVIEW_SCENARIO_TEMPLATE_V2
    from content_pipeline.scenario.prompts.regenerate_scenario_templates import REGENERATE_SCENARIO_TEMPLATE_V1
    from content_pipeline.scenario.prompts.meme_example_templates import MEME_EXAMPLE_TEMPLATE_V1
    
    # 실행 예시
    result = run_scenario_agent(
        ad_id=1,
        generate_template=GENERATE_SCENARIO_TEMPLATE_V2,
        review_template=REVIEW_SCENARIO_TEMPLATE_V2,
        regenerate_template=REGENERATE_SCENARIO_TEMPLATE_V1,
        meme_example_template=MEME_EXAMPLE_TEMPLATE_V1,
        used_templates=[
            "scenario_generation:v2",
            "scenario_review:v2",
            "scenario_regeneration:v1",
            "meme_example:v1"
        ]
    )