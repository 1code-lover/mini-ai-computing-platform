from fastapi import APIRouter, Request

from ..models import ClusterResponse, NodeUpdate, PolicyUpdate

router = APIRouter(prefix="/api/v1", tags=["cluster"])


@router.get("/cluster", response_model=ClusterResponse, summary="查询集群资源与调度策略")
def get_cluster(request: Request) -> ClusterResponse:
    return ClusterResponse.model_validate(request.app.state.service.get_cluster())


@router.patch("/cluster/policy", response_model=ClusterResponse, summary="切换调度策略")
def update_policy(payload: PolicyUpdate, request: Request) -> ClusterResponse:
    return ClusterResponse.model_validate(request.app.state.service.set_policy(payload.policy))


@router.patch("/nodes/{node_name}", response_model=ClusterResponse, summary="隔离或恢复节点调度（cordon）")
def update_node(node_name: str, payload: NodeUpdate, request: Request) -> ClusterResponse:
    return ClusterResponse.model_validate(
        request.app.state.service.set_node_cordon(node_name, payload.cordoned)
    )
