"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import offline, resource

# 固定路径路由必须先于动态 `/api/{module}` 注册。
ROUTERS = [offline, resource]
