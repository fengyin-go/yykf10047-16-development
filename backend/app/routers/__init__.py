"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, verification

# 专用流程路由放在通用资源路由之前注册，保证 /api/validation/... 的固定路径
# 不会被 /api/{module}/{entry_id} 抢先匹配。
ROUTERS = [verification, resource]
