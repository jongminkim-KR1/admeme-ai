"""
시나리오 생성 에이전트 그래프 구성
LangGraph를 사용한 노드 연결 및 실행 흐름 정의
"""
from langgraph.graph import StateGraph, START, END
from content_pipeline.scenario.scenario_state import ScenarioState
from content_pipeline.scenario.scenario_nodes import (
    generate_scenario_node,
    review_scenario_node,
    regenerate_scenario_node,
    save_scenario_node
)


def create_scenario_graph():
    """
    시나리오 생성 그래프 (검수 + 재생성 포함)
    
    Returns:
        컴파일된 LangGraph 그래프
    """
    # StateGraph 초기화
    graph = StateGraph(ScenarioState)
    
    # 노드 추가
    graph.add_node("generate_scenario", generate_scenario_node)
    graph.add_node("review_scenario", review_scenario_node)  
    graph.add_node("regenerate_scenario", regenerate_scenario_node)
    graph.add_node("save_scenario", save_scenario_node)
    
    # 엣지 연결
    graph.add_edge(START, "generate_scenario")
    graph.add_edge("generate_scenario", "save_scenario")  # 생성 후 바로 저장
    graph.add_edge("save_scenario", "review_scenario")    # 저장 후 검수
    
    # 조건부 엣지: 검수 결과에 따라 분기
    graph.add_conditional_edges(
        "review_scenario",
        should_regenerate,
        {
            "end": END,           # 승인 또는 실패 -> 종료
            "regenerate": "regenerate_scenario"  # 재생성
        }
    )
    
    graph.add_edge("regenerate_scenario", "save_scenario")

    # 그래프 컴파일
    return graph.compile()


def should_regenerate(state: ScenarioState) -> str:
    """
    검수 결과에 따라 재생성 여부 결정
    
    Args:
        state: 현재 상태
        
    Returns:
        다음 노드 이름 ("save_scenario" or "generate_scenario" or "end")
    """
    if not state.get("review_result"):
        return "end"
    
    review = state["review_result"]
    
    # 승인되면 종료
    if review.get("approved"):
        state["status"] = "completed"
        return "end"
    
    # 재시도 횟수 초과하면 종료
    if state.get("retry_count", 0) >= 3:
        state["error"] = f"최대 재시도 횟수 초과. 최종 점수: {review.get('total_score', 'N/A')}"
        state["status"] = "failed"
        return "end"
    
    # 재생성
    return "regenerate"

